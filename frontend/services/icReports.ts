import { apiDownload, apiRequest } from "@/lib/apiClient";

const v2 = "/api/v2";

export interface SectionView {
  key: string;
  title: string;
  status: "pending" | "generated" | "failed" | "edited";
  version: number | null;
  generator: string | null;
  error: string | null;
  validation: { citations?: number; removed_blocks?: number; issues?: unknown[]; missing_subsections?: string[] } | null;
  markdown?: string;
}

export interface ICReportView {
  id: string;
  version: number;
  generator: "llm" | "evidence_only";
  status: string;
  recommendation: { label: string; category: string; reasons: string[]; conditions: string[] };
  validation: Record<string, unknown> | null;
  pack_counts: Record<string, number>;
  consumer_data_status: string | null;
  created_at: string;
  progress: { done: number; total: number };
  sections: SectionView[];
}

export interface EvidenceItem {
  id: string;
  kind: string;
  text: string;
  classification: string;
  verification: string;
  sources: { title: string | null; location: string | null; quote: string | null; url?: string | null }[];
}

export const ICReportService = {
  llmStatus: () => apiRequest<{ llm_available: boolean; mode: string; note: string }>(`${v2}/ic-reports/llm-status`),
  versions: (dealId: string) => apiRequest<{ items: ICReportView[] }>(`${v2}/decisions/${dealId}/ic-reports`),
  get: (id: string) => apiRequest<ICReportView>(`${v2}/ic-reports/${id}`),
  generate: (dealId: string, generator: "llm" | "evidence_only") =>
    apiRequest<ICReportView>(`${v2}/decisions/${dealId}/ic-reports`, { method: "POST", body: { generator } }),
  regenerate: (id: string, key: string) =>
    apiRequest<ICReportView>(`${v2}/ic-reports/${id}/sections/${key}/regenerate`, { method: "POST" }),
  edit: (id: string, key: string, markdown: string) =>
    apiRequest<{ version: number }>(`${v2}/ic-reports/${id}/sections/${key}`, { method: "PUT", body: { markdown } }),
  evidence: (id: string, item: string) => apiRequest<EvidenceItem>(`${v2}/ic-reports/${id}/evidence/${item}`),
  download: (id: string, version: number, format: "pdf" | "docx" | "markdown") =>
    apiDownload(`${v2}/ic-reports/${id}/export?format=${format}`, `ic-report-v${version}.${format === "markdown" ? "md" : format}`),
};
