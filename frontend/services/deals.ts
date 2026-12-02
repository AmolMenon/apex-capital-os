import { apiRequest } from "@/lib/apiClient";
import type { Claim, Deal, DealCreateInput, EvidenceItem, ExtractionResult, UploadResult, WorkQueueItem } from "@/types";

export { ApiError as DealsServiceError } from "@/lib/apiClient";

const base = "/api/v1/decisions";

export const DealsService = {
  getDeals: () => apiRequest<Deal[]>(`${base}/`),

  getDeal: (id: string | number) => apiRequest<Deal>(`${base}/${id}`),

  createDeal: (data: DealCreateInput) => apiRequest<Deal>(`${base}/`, { method: "POST", body: data }),

  updateStatus: (id: string | number, status: string) =>
    apiRequest<Deal>(`${base}/${id}/status?status=${encodeURIComponent(status)}`, { method: "PATCH" }),

  uploadDeck: (id: string | number, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return apiRequest<UploadResult>(`${base}/${id}/upload`, { method: "POST", body: form });
  },

  extractClaims: (id: string | number, documentId: number) =>
    apiRequest<ExtractionResult>(`${base}/${id}/documents/${documentId}/extract-claims`, { method: "POST" }),

  getEvidence: (id: string | number) => apiRequest<EvidenceItem[]>(`${base}/${id}/evidence`),

  getClaims: (id: string | number) => apiRequest<Claim[]>(`${base}/${id}/claims`),

  runInvestorReview: (id: string | number) =>
    apiRequest<Record<string, unknown>>(`${base}/${id}/investor_review`, { method: "POST" }),

  getTimeline: (id: string | number) => apiRequest<unknown>(`${base}/${id}/timeline`),

  getExecutiveSummary: (id: string | number) => apiRequest<unknown>(`${base}/${id}/executive-summary`),

  getSlideReview: (id: string | number) => apiRequest<unknown>(`${base}/${id}/slide-review`),

  getWorkQueue: (id: string | number) => apiRequest<{ work_queue: WorkQueueItem[] }>(`${base}/${id}/work-queue`),
};
