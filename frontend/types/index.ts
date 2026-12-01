/**
 * Types mirroring the backend API (backend/schemas/decision.py and routes).
 * Phase 0 replaced a 460-line legacy `Deal` interface that described fields
 * the API never returns (e.g. it lacked `title`, which the API does return).
 * Phase 1 will generate these from the OpenAPI schema.
 */

export interface DealSubject {
  id: number;
  name: string;
  description?: string | null;
  metadata_json?: string | null;
  created_at: string;
  updated_at: string;
}

/** A deal; the backend still calls this a "decision". */
export interface Deal {
  id: number;
  subject_id: number;
  domain_pack_id?: string | null;
  title: string;
  description?: string | null;
  status?: string | null;
  created_at: string;
  updated_at: string;
  subject?: DealSubject | null;
}

export interface DealCreateInput {
  title?: string;
  startup_name?: string;
  description?: string;
  status?: string;
}

export interface EvidenceItem {
  id: number | string;
  decision_id: number;
  title: string;
  content?: string | null;
  source_url?: string | null;
  evidence_type: string;
  metadata_json?: string | null;
  created_at: string;
}

export interface Claim {
  id: number;
  statement: string;
  provenance_type: string;
  confidence?: number | null;
  verification_status?: string | null;
  source_chunk_id?: number | null;
}

export interface UploadResult {
  document_id: number;
  filename: string;
  message: string;
}

export interface ExtractionResult {
  extracted_claims: number;
  chunks_processed: number;
  total_chunks: number;
  next_start: number | null;
  message: string;
}

export interface WorkQueueItem {
  id: number;
  title: string;
  priority?: string | null;
  status?: string | null;
  problem?: string | null;
}

export interface CurrentUser {
  id: number;
  email: string;
  name: string;
  role: string;
}
