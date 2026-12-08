"""v2 document intelligence API: upload (versioned, deduplicated), document and
version status, anchored segments, hybrid search and (Phase 3B, when document
storage is enabled) asynchronous ingestion and reprocessing. Tenant-scoped; RFC 7807.

Upload status codes: 201 processed synchronously (storage disabled), 202 stored
and queued for the worker (storage enabled), 200 identical bytes already uploaded.
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from core.config import settings
from core.problems import Problem
from db.database import get_db
from blobstore import BlobStoreError
from db.models import AgentJob, DocDocument, DocSegment, DocVersion
from docintel import exclusions, retrieval
from docintel.errors import DocumentRejected, TOO_LARGE
from docintel.service import (DocumentNotFound, DocumentService, OriginalNotStored, StorageDisabled,
                              classify_override, current_classification, decision_workspace, ingest_job_key,
                              member_workspaces)

router = APIRouter()
NOT_FOUND = Problem(404, "NOT_FOUND", "Not found")


class VersionView(BaseModel):
    id: str
    document_id: str
    filename: str
    version_no: int
    status: str
    error_code: Optional[str]
    format: Optional[str]
    size_bytes: int
    content_sha256: str
    unit_count: Optional[int]
    segment_count: Optional[int]
    details: Optional[dict]
    embedding_model: Optional[str]
    stored_original: bool = False
    reprocess_of: Optional[str] = None
    job_id: Optional[str] = None


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=1000)
    k: int = Field(default=8, ge=1, le=50)
    mode: Literal["hybrid", "keyword", "semantic"] = "hybrid"


def _version_views(db, versions: list[DocVersion], d: DocDocument) -> list[VersionView]:
    keys = {ingest_job_key(v.public_id): v for v in versions}
    jobs = {k: j for k, j in db.query(AgentJob.idempotency_key, AgentJob.public_id)
            .filter(AgentJob.workspace_id == d.workspace_id, AgentJob.idempotency_key.in_(list(keys))).all()} \
        if keys else {}
    sources = {i: p for i, p in db.query(DocVersion.id, DocVersion.public_id).filter(
        DocVersion.id.in_([v.reprocess_of_id for v in versions if v.reprocess_of_id])).all()}
    return [VersionView(id=v.public_id, document_id=d.public_id, filename=d.filename, version_no=v.version_no,
                        status=v.status, error_code=v.error_code, format=v.format, size_bytes=v.size_bytes,
                        content_sha256=v.content_sha256, unit_count=v.unit_count, segment_count=v.segment_count,
                        details=v.details, embedding_model=v.embedding_model,
                        stored_original=v.storage_key is not None, reprocess_of=sources.get(v.reprocess_of_id),
                        job_id=jobs.get(ingest_job_key(v.public_id)))
            for v in versions]


def _version_view(db, v: DocVersion, d: DocDocument) -> VersionView:
    return _version_views(db, [v], d)[0]


_member_workspaces = member_workspaces
STORAGE_UNAVAILABLE = Problem(503, "STORAGE_UNAVAILABLE", "Document storage unavailable", headers={"Retry-After": "30"})


async def _read_limited(upload: UploadFile) -> bytes:
    data = await upload.read(settings.DOCINTEL_MAX_BYTES + 1)
    if len(data) > settings.DOCINTEL_MAX_BYTES:
        raise Problem(413, TOO_LARGE, "File too large", f"limit is {settings.DOCINTEL_MAX_BYTES} bytes")
    return data


UPLOAD_PROVENANCE = ("record", "third_party", "company_narrative", "presentation")


def _require(user, action: str) -> None:
    """Investment-team role policy (diligence/policy.py): Founder accounts never read deal
    documents; Viewers are read-only."""
    from diligence import policy

    if not policy.allowed(user, action):
        raise Problem(403, "FORBIDDEN", "Your role does not permit this action on deal documents")


@router.post("/decisions/{decision_id}/documents", response_model=VersionView, status_code=201,
             responses={200: {"description": "identical bytes already uploaded"},
                        202: {"description": "stored and queued for asynchronous ingestion"}})
async def upload_document(decision_id: int, response: Response, file: UploadFile = File(...),
                          provenance: Optional[str] = Form(None),
                          db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    try:
        decision_workspace(db, user, decision_id)
    except DocumentNotFound:
        raise NOT_FOUND
    _require(user, "start")
    if provenance is not None and provenance not in UPLOAD_PROVENANCE:
        raise Problem(422, "INVALID_PROVENANCE", "provenance must be one of: " + ", ".join(UPLOAD_PROVENANCE))
    data = await _read_limited(file)
    svc = DocumentService(db)
    try:
        version = svc.ingest(user, decision_id, file.filename or "", data)
    except DocumentNotFound:
        raise NOT_FOUND
    except DocumentRejected as exc:
        raise Problem(413 if exc.code == TOO_LARGE else 422, exc.code, "Document rejected")
    except BlobStoreError:
        raise STORAGE_UNAVAILABLE  # nothing was recorded; the client may retry
    doc = db.get(DocDocument, version.document_id)
    if provenance is not None and doc.provenance != "public_consumer":
        doc.provenance = provenance           # tagged by the uploader; public_consumer is reserved for Apex
        db.commit()
    if not svc.created:
        response.status_code = 200  # identical bytes already ingested
    elif version.status == "queued":
        response.status_code = 202
    if version.status in ("rejected", "failed"):
        raise Problem(422, version.error_code or "PROCESSING_FAILED", "Document could not be processed",
                      version_id=version.public_id)
    return _version_view(db, version, doc)


@router.post("/documents/versions/{version_id}/reprocess", response_model=VersionView, status_code=202,
             responses={200: {"description": "a reprocessing of this original is already pending"}})
def reprocess_version(version_id: str, response: Response, db: Session = Depends(get_db),
                      user=Depends(get_current_active_user)):
    """Re-derive segments from the stored original into a new version (no re-upload)."""
    _require(user, "start")
    svc = DocumentService(db)
    try:
        version = svc.reprocess(user, version_id)
    except DocumentNotFound:
        raise NOT_FOUND
    except StorageDisabled:
        raise Problem(409, StorageDisabled.code, "Document storage is not enabled")
    except OriginalNotStored:
        raise Problem(409, OriginalNotStored.code, "The original of this version was not stored")
    if not svc.created:
        response.status_code = 200
    return _version_view(db, version, db.get(DocDocument, version.document_id))


@router.get("/decisions/{decision_id}/documents")
def list_documents(decision_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    """The deal's data room: each document with its latest version and provenance."""
    try:
        decision_workspace(db, user, decision_id)
    except DocumentNotFound:
        raise NOT_FOUND
    _require(user, "read")
    out = []
    for d in db.query(DocDocument).filter_by(decision_id=decision_id).order_by(DocDocument.filename).all():
        v = db.query(DocVersion).filter_by(document_id=d.id).order_by(DocVersion.version_no.desc()).first()
        out.append({"document_id": d.public_id, "filename": d.filename, "provenance": d.provenance,
                    "latest": _version_view(db, v, d).model_dump() if v else None,
                    "classification": current_classification(db, d, v),
                    "exclusion": exclusions.state(db, d)})
    return {"items": out}


class ExclusionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    excluded: bool
    reason: str = Field(min_length=5, max_length=2000)


@router.post("/documents/{document_id}/exclusion", status_code=201)
def set_exclusion(document_id: str, body: ExclusionIn, db: Session = Depends(get_db),
                  user=Depends(get_current_active_user)):
    """Exclude a document from retrieval, finance and later diligence runs (or restore it). Append-only, with a
    reason; the document and its versions stay stored and earlier citations still resolve."""
    doc = db.query(DocDocument).filter_by(public_id=document_id).first()
    if doc is None or doc.workspace_id not in _member_workspaces(db, user):
        raise NOT_FOUND
    _require(user, "start")
    cur = exclusions.state(db, doc)
    if bool(cur and cur["excluded"]) == body.excluded:
        raise Problem(409, "NO_CHANGE", "The document is already " + ("excluded" if body.excluded else "included"))
    exclusions.set_excluded(db, doc, body.excluded, body.reason, user.id)
    db.commit()
    return {"document_id": doc.public_id, "exclusion": exclusions.state(db, doc)}


@router.get("/decisions/{decision_id}/documents/duplicates")
def document_duplicates(decision_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    """Exact and near-duplicate documents across filenames (for review; nothing is merged or hidden)."""
    from docintel import duplicates

    try:
        decision_workspace(db, user, decision_id)
    except DocumentNotFound:
        raise NOT_FOUND
    _require(user, "read")
    return duplicates.find(db, decision_id)


class ClassificationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doc_type: str
    reason: str = Field(min_length=3, max_length=1000)


@router.post("/documents/{document_id}/classification", status_code=201)
def set_classification(document_id: str, body: ClassificationIn, db: Session = Depends(get_db),
                       user=Depends(get_current_active_user)):
    """Analyst override of the document type (append-only; the latest override wins over the rules)."""
    doc = db.query(DocDocument).filter_by(public_id=document_id).first()
    if doc is None or doc.workspace_id not in _member_workspaces(db, user):
        raise NOT_FOUND
    _require(user, "start")
    try:
        classify_override(db, user, doc, body.doc_type, body.reason)
    except ValueError:
        raise Problem(422, "INVALID_DOC_TYPE", "Unknown document type", body.doc_type)
    v = db.query(DocVersion).filter_by(document_id=doc.id).order_by(DocVersion.version_no.desc()).first()
    return current_classification(db, doc, v)


@router.get("/documents/{document_id}", response_model=list[VersionView])
def document_versions(document_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    doc = db.query(DocDocument).filter_by(public_id=document_id).first()
    if doc is None or doc.workspace_id not in _member_workspaces(db, user):
        raise NOT_FOUND
    _require(user, "read")
    versions = db.query(DocVersion).filter_by(document_id=doc.id).order_by(DocVersion.version_no.desc()).all()
    return _version_views(db, versions, doc)


@router.get("/documents/versions/{version_id}/segments")
def version_segments(version_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user),
                     limit: int = Query(default=50, ge=1, le=200), after_seq: int = Query(default=0, ge=0)):
    v = db.query(DocVersion).filter_by(public_id=version_id).first()
    if v is None or v.workspace_id not in _member_workspaces(db, user):
        raise NOT_FOUND
    _require(user, "read")
    rows = (db.query(DocSegment).filter(DocSegment.version_id == v.id, DocSegment.seq > after_seq)
            .order_by(DocSegment.seq).limit(limit + 1).all())
    items = [{"segment_id": s.id, "seq": s.seq, "kind": s.kind, "anchor": s.anchor, "anchor_label": s.anchor_label,
              "text": s.text, "table_data": s.table_data, "text_sha256": s.text_sha256} for s in rows[:limit]]
    return {"items": items, "next_after_seq": rows[limit - 1].seq if len(rows) > limit else None}


@router.post("/decisions/{decision_id}/search")
def search_documents(decision_id: int, body: SearchRequest, db: Session = Depends(get_db),
                     user=Depends(get_current_active_user)):
    try:
        workspace_id = decision_workspace(db, user, decision_id)
    except DocumentNotFound:
        raise NOT_FOUND
    _require(user, "read")
    try:
        results = retrieval.search(db, workspace_id=workspace_id, decision_id=decision_id, query=body.query,
                                   k=body.k, mode=body.mode)
    except ValueError as exc:
        raise Problem(422, "INVALID_QUERY", "Invalid query", str(exc))
    return {"items": [e.to_dict() for e in results]}
