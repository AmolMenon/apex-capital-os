from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Query
from sqlalchemy.orm import Session
from typing import List, Any, Optional
import os
import logging
import tempfile
from db.database import get_db
from auth.dependencies import get_current_active_user, require_decision_access, require_decision_write
from db.models import Decision
import database.crud as crud
from schemas.evidence import EvidenceCreate, EvidenceResponse
import db.models as db_models
from services.ingestion_service import IngestionService
from routes._llm import decision_llm_provider
from services.llm_provider import BaseLLMProvider, get_llm_provider
from core.config import settings

logger = logging.getLogger(__name__)
router = APIRouter()

ALLOWED_UPLOAD_EXTENSIONS = {"pdf", "txt", "md"}
_UPLOAD_CHUNK = 1024 * 1024


def _safe_filename(raw: Optional[str]) -> str:
    """Strip any directory components; the client filename is metadata only, never a path."""
    name = os.path.basename((raw or "").replace("\\", "/")).strip()
    return name[:255] or "upload"


@router.post("/{decision_id}/upload")
def upload_evidence_file(
    decision_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    decision: Decision = Depends(require_decision_write)
):
    # Phase 0 (SYSTEM_AUDIT S1): previously wrote to f"/tmp/{file.filename}",
    # allowing path traversal, with no size limit and no type check before a
    # Document row was committed.
    filename = _safe_filename(file.filename)
    file_ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if file_ext not in ALLOWED_UPLOAD_EXTENSIONS:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported file type '.{file_ext}'. Allowed: {', '.join(sorted(ALLOWED_UPLOAD_EXTENSIONS))}.",
        )

    fd, temp_path = tempfile.mkstemp(prefix="apex_upload_", suffix=f".{file_ext}")
    try:
        written = 0
        with os.fdopen(fd, "wb") as buffer:
            while True:
                block = file.file.read(_UPLOAD_CHUNK)
                if not block:
                    break
                written += len(block)
                if written > settings.MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"File exceeds the {settings.MAX_UPLOAD_BYTES // (1024 * 1024)} MB upload limit.",
                    )
                buffer.write(block)

        try:
            document = IngestionService.ingest_document(
                db=db,
                decision_id=decision_id,
                file_path=temp_path,
                filename=filename,
                file_type=file_ext,
            )
        except Exception:
            db.rollback()
            logger.exception("Failed to parse uploaded document for decision %s", decision_id)
            raise HTTPException(status_code=422, detail="The document could not be parsed.")
        return {"document_id": document.id, "filename": document.filename, "message": "Ingestion successful"}
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)

@router.post("/{decision_id}/evidence", response_model=EvidenceResponse)
def add_evidence(
    decision_id: int,
    evidence: EvidenceCreate,
    db: Session = Depends(get_db),
    decision: Decision = Depends(require_decision_write)
):
    # The authorised path parameter is authoritative; a decision_id in the body
    # is ignored (previously an IDOR, SYSTEM_AUDIT S7).
    data = evidence.model_dump(exclude={"decision_id"})
    db_evidence = db_models.Evidence(**data, decision_id=decision.id)
    db.add(db_evidence)
    db.commit()
    db.refresh(db_evidence)
    return db_evidence

@router.post("/{decision_id}/documents/{document_id}/extract-claims")
def extract_claims(
    decision_id: int,
    document_id: int,
    start: int = Query(0, ge=0, description="Index of the first chunk to process"),
    limit: Optional[int] = Query(None, ge=1, description="Maximum chunks to process (default: all remaining)"),
    db: Session = Depends(get_db),
    decision: Decision = Depends(require_decision_write),
    llm: BaseLLMProvider = Depends(decision_llm_provider),
):
    from services.extraction_service import ExtractionService

    document = db.query(db_models.Document).filter(db_models.Document.id == document_id, db_models.Document.decision_id == decision_id).first()
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    chunks = sorted(document.chunks, key=lambda c: c.chunk_index or 0)
    selected = chunks[start:start + limit] if limit else chunks[start:]

    # LLM failures propagate to the sanitised 502/503 handlers in main.py.
    all_claims = []
    for chunk in selected:
        all_claims.extend(ExtractionService.extract_claims_from_chunk(db, decision_id, chunk, llm_provider=llm))

    return {
        "extracted_claims": len(all_claims),
        "chunks_processed": len(selected),
        "total_chunks": len(chunks),
        "next_start": start + len(selected) if start + len(selected) < len(chunks) else None,
        "message": "Extraction complete",
    }

@router.get("/{decision_id}/claims")
def get_decision_claims(
    decision_id: int,
    db: Session = Depends(get_db),
    decision: Decision = Depends(require_decision_access)
):
    claims = db.query(db_models.Claim).filter(db_models.Claim.decision_id == decision_id).all()
    return [{
        "id": c.id,
        "statement": c.statement,
        "provenance_type": c.provenance_type,
        "confidence": c.confidence,
        "verification_status": c.verification_status,
        "source_chunk_id": c.source_chunk_id
    } for c in claims]

@router.get("/{decision_id}/evidence")
def get_evidence(
    decision_id: int,
    db: Session = Depends(get_db),
    decision: Decision = Depends(require_decision_access)
):
    # We will return the legacy evidence PLUS the new documents formatted similarly for the UI
    legacy_evidence = db.query(db_models.Evidence).filter(db_models.Evidence.decision_id == decision_id).all()
    documents = db.query(db_models.Document).filter(db_models.Document.decision_id == decision_id).all()
    
    combined = []
    for e in legacy_evidence:
        combined.append({
            "id": e.id,
            "decision_id": e.decision_id,
            "title": e.title,
            "content": e.content,
            "source_url": e.source_url,
            "evidence_type": e.evidence_type,
            "metadata_json": e.metadata_json,
            "created_at": e.created_at
        })
    
    for d in documents:
        combined.append({
            "id": f"doc_{d.id}",
            "decision_id": d.decision_id,
            "title": d.filename,
            "content": f"Parsed Document ({len(d.chunks)} chunks)",
            "source_url": None,
            "evidence_type": "Document",
            "metadata_json": d.metadata_json,
            "created_at": d.created_at
        })
        
    return combined
