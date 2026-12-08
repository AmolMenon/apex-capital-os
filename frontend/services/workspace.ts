/**
 * v2 deal-workspace API: deal profile and activity, documents (classification, duplicates), financial analysis,
 * market sizing and competitors, the risk register, and the IC review workflow. Thin typed wrappers only; every
 * failure surfaces as an ApiError for the caller to render.
 */
import { apiRequest } from "@/lib/apiClient";

const v2 = "/api/v2";

export interface DealProfile {
  company_name: string | null;
  sector: string | null;
  sub_sector: string | null;
  business_model: string | null;
  country: string | null;
  stage: string | null;
  currency: string | null;
  round_name: string | null;
  round_size: string | null;
  pre_money_valuation: string | null;
  description: string | null;
  archived_at: string | null;
  version_no: number;
  [k: string]: unknown;
}

export interface Activity {
  kind: string;
  summary: string;
  actor_id: number | null;
  created_at: string;
}

export interface DocumentRow {
  document_id: string;
  filename: string;
  provenance: string | null;
  latest: { id: string; version_no: number; status: string; error_code: string | null; format: string | null; segment_count: number | null } | null;
  classification: { doc_type: string; label: string; method: string; confidence?: string; [k: string]: unknown } | null;
  exclusion?: { excluded: boolean; reason: string; at: string } | null;
}

export interface DocRef {
  document_id: string;
  filename: string;
  version_no: number;
}

export interface Calculation {
  id: string;
  section?: string;
  metric: string;
  period: string | null;
  value: unknown;
  unit: string | null;
  currency: string | null;
  formula: string;
  formula_version: string;
  validation: { status: string; issues: string[] };
  inputs?: { name: string; value: unknown; source?: Record<string, unknown> }[];
  assumptions?: unknown[];
}

/** A revenue fact whose source does not state its GST treatment (subset of the finance fact view). */
export interface FinFactRow {
  id: string;
  status: string;
  line_item: string | null;
  value: string | null;
  tax_treatment: string;
  missing: string[];
  flags: string[];
  period: { label: string | null };
  source: { document: string | null; document_id: string | null; cell: string | null };
}

export interface FinPolicy {
  version: number;
  status: string;
  body: { tax_attestations?: Record<string, string> } & Record<string, unknown>;
}

export interface RunView {
  id: string;
  kind: string;
  engine_version: string;
  status: string;
  created_at: string;
  summary: Record<string, unknown> | null;
  sections: Record<string, Calculation[]>;
}

export interface Competitor {
  id: string;
  name: string;
  category: string | null;
  price_tier: string | null;
  channels: string[];
  is_direct: boolean;
  basis: string;
  positioning: string | null;
  total_funding: string | null;
  currency: string | null;
  active: boolean;
  evidenced: boolean;
  version_no: number;
}

export interface Risk {
  id: string;
  title: string;
  category: string;
  description: string | null;
  likelihood: string;
  impact: string;
  rating: number;
  status: string;
  status_reason: string | null;
  mitigation: string | null;
  origin: string;
  evidence: Record<string, unknown>[];
  version_no: number;
}

export interface RiskSuggestion {
  rule: string;
  title: string;
  category: string;
  likelihood: string;
  impact: string;
  why: string;
  adopted: boolean;
}

export interface RiskRegister {
  items: Risk[];
  summary: { open: number; critical_or_high_open: number; without_mitigation: number; by_category: Record<string, number> };
  suggestions: RiskSuggestion[];
}

export interface ReviewView {
  report_id: string;
  version: number;
  state: "draft" | "submitted" | "changes_requested" | "approved" | "rejected" | "decided";
  report_status: string;
  recommendation: string | null;
  decision: {
    decision: string;
    rationale: string;
    conditions: string[] | null;
    overrides_recommendation: boolean;
    role: string | null;
    at: string;
  } | null;
  trail: { id: string; action: string; decision: string | null; rationale: string | null; actor_id: number | null; actor_role: string | null; at: string }[];
}

export type ReviewAction = "submitted" | "changes_requested" | "approved" | "rejected" | "decision_recorded" | "comment";

const d = (id: string | number) => `${v2}/decisions/${id}`;

export const WorkspaceService = {
  profile: (id: string) => apiRequest<DealProfile>(`${d(id)}/profile`),
  activity: (id: string) => apiRequest<{ items: Activity[] }>(`${d(id)}/activity`),

  documents: (id: string) => apiRequest<{ items: DocumentRow[] }>(`${d(id)}/documents`),
  uploadDocument: (id: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return apiRequest<Record<string, unknown>>(`${d(id)}/documents`, { method: "POST", body: form });
  },
  duplicates: (id: string) =>
    apiRequest<{
      exact: { content_sha256: string; documents: DocRef[] }[];
      near: { kind: string; similarity: number; shared_segments: number; documents: DocRef[] }[];
    }>(`${d(id)}/documents/duplicates`),
  classify: (documentId: string, doc_type: string, reason: string) =>
    apiRequest<unknown>(`${v2}/documents/${documentId}/classification`, { method: "POST", body: { doc_type, reason } }),

  setExcluded: (documentId: string, excluded: boolean, reason: string) =>
    apiRequest<unknown>(`${v2}/documents/${documentId}/exclusion`, { method: "POST", body: { excluded, reason } }),

  ingestFinancials: (id: string, document_id: string) =>
    apiRequest<Record<string, unknown>>(`${d(id)}/finance/ingest`, { method: "POST", body: { document_id } }),
  runAnalysis: (id: string) => apiRequest<RunView>(`${d(id)}/financial-analysis/run`, { method: "POST" }),
  revenueFacts: (id: string) =>
    apiRequest<{ items: FinFactRow[] }>(`${d(id)}/finance/facts?line_item=net_revenue&limit=2000`),
  financePolicy: (id: string) => apiRequest<FinPolicy>(`${d(id)}/finance/policy`),
  attestTax: (id: string, document_id: string, treatment: "excl_gst" | null, reason: string) =>
    apiRequest<FinPolicy>(`${d(id)}/finance/policy`, {
      method: "POST", body: { tax_attestation: { document_id, treatment }, reason } }),
  analysis: (id: string) => apiRequest<{ run: RunView | null }>(`${d(id)}/financial-analysis`),
  calculation: (calcId: string) => apiRequest<Calculation>(`${v2}/financial-calculations/${calcId}`),

  competitors: (id: string) =>
    apiRequest<{ items: Competitor[]; summary: Record<string, number>; gaps: string[] }>(`${d(id)}/competitors`),
  addCompetitor: (id: string, body: Partial<Competitor> & { name: string }) =>
    apiRequest<Competitor>(`${d(id)}/competitors`, { method: "POST", body }),
  importCompetitors: (id: string) =>
    apiRequest<Record<string, unknown>>(`${d(id)}/competitors/import-from-diligence`, { method: "POST", body: {} }),
  marketSizing: (id: string) =>
    apiRequest<{ model: { id: string; name: string; version_no: number; inputs: Record<string, unknown> } | null; run: RunView | null; claims_on_record: Record<string, unknown>[] }>(
      `${d(id)}/market-sizing`),
  saveMarketSizing: (id: string, inputs: Record<string, unknown>, notes?: string) =>
    apiRequest<{ run: RunView }>(`${d(id)}/market-sizing`, { method: "POST", body: { name: "default", inputs, notes } }),

  risks: (id: string) => apiRequest<RiskRegister>(`${d(id)}/risks`),
  addRisk: (id: string, body: Pick<Risk, "title" | "category" | "likelihood" | "impact"> & { description?: string; mitigation?: string }) =>
    apiRequest<Risk>(`${d(id)}/risks`, { method: "POST", body }),
  adoptRisk: (id: string, rule: string) => apiRequest<Risk>(`${d(id)}/risks/adopt`, { method: "POST", body: { rule } }),
  updateRisk: (riskId: string, body: Partial<Risk> & { expected_version?: number }) =>
    apiRequest<Risk>(`${v2}/risks/${riskId}`, { method: "PATCH", body }),
  setRiskStatus: (riskId: string, status: string, reason?: string, expected_version?: number) =>
    apiRequest<Risk>(`${v2}/risks/${riskId}/status`, { method: "POST", body: { status, reason, expected_version } }),

  review: (reportId: string) => apiRequest<ReviewView>(`${v2}/ic-reports/${reportId}/review`),
  act: (reportId: string, body: { action: ReviewAction; rationale?: string; decision?: string; conditions?: string[] }) =>
    apiRequest<ReviewView>(`${v2}/ic-reports/${reportId}/review`, { method: "POST", body }),
};

export interface TaskRow {
  id: string;
  decision_id: number;
  company_name: string;
  kind: string;
  title: string;
  status: string;
  priority: string | null;
  workstream: string | null;
  assignee: { id: number; name: string } | null;
  due_date: string | null;
  overdue: boolean;
}

export const TaskService = {
  inbox: (mine: boolean) => apiRequest<{ items: TaskRow[] }>(`${v2}/tasks?mine=${mine}`),
};

// ------------------------------------------------------------------------------------------ profile and team
export interface DealOptions {
  stages: { key: string; label: string }[];
  business_models: string[];
  team_roles: string[];
  person_basis: string[];
}

export interface TeamMember { id: number; user_id: number; name: string; email: string; role: string; added_at: string }
export interface WorkspaceMember { id: number; name: string; email: string; role: string }

export interface Person {
  id: string;
  name: string;
  title: string | null;
  is_founder: boolean;
  background: string | null;
  profile_url: string | null;
  equity_pct: string | null;
  basis: string;
  notes: string | null;
  active: boolean;
  updated_at: string;
}

export type PersonInput = Partial<Omit<Person, "id" | "active" | "updated_at">>;

// --------------------------------------------------------------------------------------------- evidence
export interface StatementSummary {
  id: string;
  key: string;
  kind: string;
  module: string | null;
  subject: string | null;
  metric: string | null;
  period: string | null;
  text: string | null;
  classification: string | null;
  verification: string | null;
  confidence: string | null;
  lifecycle: string | null;
  version: number | null;
  value: string | null;
  unit: string | null;
  version_period: string | null;
  origin: string | null;
  analyst_corrected: boolean;
  analyst_review_required: boolean;
}

export interface EvidenceSource {
  id: string;
  kind: string;
  title: string | null;
  provenance: string | null;
  reliability: string | null;
  reliability_basis: string | null;
  url: string | null;
  source_date: string | null;
  retrieved_at: string | null;
}

export interface StatementVersion {
  version: number;
  text: string;
  value: string | null;
  unit: string | null;
  currency: string | null;
  period: string | null;
  classification: string;
  verification: string;
  confidence: string | null;
  lifecycle: string;
  origin: string;
  stage: string | null;
  change_reason: string | null;
  recorded_at: string | null;
  source_date: string | null;
  created_by: number | null;
  attributes: Record<string, unknown> | null;
  evidence: {
    source: EvidenceSource | null;
    segment_id: string | null;
    location: string | null;
    quote: string | null;
    quote_verified: boolean | null;
    role: string | null;
  }[];
}

export interface StatementTrace {
  statement: StatementSummary;
  versions: StatementVersion[];
  links: { id: string; relation: string; direction: string; other: StatementSummary; origin: string; note: string | null; active: boolean }[];
  events: { action: string; actor: string; comment: string | null; detail: Record<string, unknown> | null; at: string | null }[];
}

export const CLASSIFICATIONS = ["verified_fact", "management_claim", "third_party_claim", "analyst_calculation",
  "analyst_interpretation", "hypothesis", "unavailable", "assumption"] as const;
export const VERIFICATION_ACTIONS = ["analyst_verified", "disputed", "rejected", "unverified"] as const;

// ------------------------------------------------------------------------------------------ model inputs
export interface FinModel {
  id: string;
  kind: string;
  name: string;
  version_no: number;
  inputs: Record<string, unknown>;
  notes: string | null;
  created_at?: string;
  [k: string]: unknown;
}

export const DealWorkspaceService = {
  options: () => apiRequest<DealOptions>(`${v2}/deals/options`),
  saveProfile: (id: string, body: Record<string, unknown>) =>
    apiRequest<DealProfile>(`${d(id)}/profile`, { method: "PATCH", body }),
  team: (id: string) => apiRequest<{ items: TeamMember[]; assignable: WorkspaceMember[] }>(`${d(id)}/team`),
  addTeam: (id: string, user_id: number, role: string) =>
    apiRequest<{ items: TeamMember[] }>(`${d(id)}/team`, { method: "POST", body: { user_id, role } }),
  removeTeam: (id: string, memberId: number) =>
    apiRequest<{ items: TeamMember[] }>(`${d(id)}/team/${memberId}/remove`, { method: "POST" }),
  people: (id: string, includeInactive = false) =>
    apiRequest<{ items: Person[] }>(`${d(id)}/people?include_inactive=${includeInactive}`),
  addPerson: (id: string, body: PersonInput) => apiRequest<Person>(`${d(id)}/people`, { method: "POST", body }),
  updatePerson: (personId: string, body: PersonInput) =>
    apiRequest<Person>(`${v2}/people/${personId}`, { method: "PATCH", body }),
  deactivatePerson: (personId: string) => apiRequest<Person>(`${v2}/people/${personId}/deactivate`, { method: "POST" }),

  statements: (id: string, includeWithdrawn = false) =>
    apiRequest<{ items: StatementSummary[]; total: number }>(
      `${d(id)}/statements?include_withdrawn=${includeWithdrawn}&limit=2000`),
  statement: (sid: string) => apiRequest<StatementTrace>(`${v2}/statements/${sid}`),
  reclassify: (sid: string, classification: string, reason: string) =>
    apiRequest<StatementSummary>(`${v2}/statements/${sid}/classification`, { method: "POST", body: { classification, reason } }),
  verify: (sid: string, status: string, reason: string) =>
    apiRequest<StatementSummary>(`${v2}/statements/${sid}/verification`, { method: "POST", body: { status, reason } }),
  correct: (sid: string, body: { text?: string; value?: string; unit?: string; period?: string; reason: string }) =>
    apiRequest<StatementSummary>(`${v2}/statements/${sid}/correction`, { method: "POST", body }),
  comment: (sid: string, text: string) =>
    apiRequest<unknown>(`${v2}/statements/${sid}/comments`, { method: "POST", body: { text } }),

  engine: () => apiRequest<{ engine_version: string; model_kinds: string[]; returns_basis: string }>(`${v2}/financial-engine`),
  models: (id: string, allVersions = false) =>
    apiRequest<{ items: FinModel[] }>(`${d(id)}/fin-models?all_versions=${allVersions}`),
  model: (modelId: string) => apiRequest<{ model: FinModel; run: RunView | null }>(`${v2}/fin-models/${modelId}`),
  saveModel: (id: string, body: { kind: string; name: string; inputs: Record<string, unknown>; notes?: string }) =>
    apiRequest<{ model: FinModel; run: RunView }>(`${d(id)}/fin-models`, { method: "POST", body }),
  preview: (id: string, kind: string, inputs: Record<string, unknown>) =>
    apiRequest<{ stored: false; engine_version: string; sections: Record<string, Calculation[]> }>(
      `${d(id)}/fin-models/preview`, { method: "POST", body: { kind, inputs } }),
};
