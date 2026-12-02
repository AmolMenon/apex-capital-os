"""v2 document intelligence API: upload (versioned, deduplicated), document and
version status, anchored segments, and hybrid search. Tenant-scoped; RFC 7807."""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from core.config import settings
from core.problems import Problem
from db.database import get_db
from db.models import DocDocument, DocSegment, DocVersion, WorkspaceMembership
from docintel import retrieval
from docintel.errors import DocumentRejected, TOO_LARGE
from docintel.service import DocumentNotFound, DocumentService, decision_workspace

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


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=1000)
    k: int = Field(default=8, ge=1, le=50)
    mode: Literal["hybrid", "keyword", "semantic"] = "hybrid"


def _version_view(v: DocVersion, d: DocDocument) -> VersionView:
    return VersionView(id=v.public_id, document_id=d.public_id, filename=d.filename, version_no=v.version_no,
                       status=v.status, error_code=v.error_code, format=v.format, size_bytes=v.size_bytes,
                       content_sha256=v.content_sha256, unit_count=v.unit_count, segment_count=v.segment_count,
                       details=v.details, embedding_model=v.embedding_model)


def _member_workspaces(db, user) -> set[int]:
    return {w for (w,) in db.query(WorkspaceMembership.workspace_id).filter_by(user_id=user.id).all()}


async def _read_limited(upload: UploadFile) -> bytes:
    data = await upload.read(settings.DOCINTEL_MAX_BYTES + 1)
    if len(data) > settings.DOCINTEL_MAX_BYTES:
        raise Problem(413, TOO_LARGE, "File too large", f"limit is {settings.DOCINTEL_MAX_BYTES} bytes")
    return data


@router.post("/decisions/{decision_id}/documents", response_model=VersionView, status_code=201)
async def upload_document(decision_id: int, response: Response, file: UploadFile = File(...),
                          db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    try:
        decision_workspace(db, user, decision_id)
    except DocumentNotFound:
        raise NOT_FOUND
    data = await _read_limited(file)
    svc = DocumentService(db)
    try:
        version = svc.ingest(user, decision_id, file.filename or "", data)
    except DocumentNotFound:
        raise NOT_FOUND
    except DocumentRejected as exc:
        raise Problem(413 if exc.code == TOO_LARGE else 422, exc.code, "Document rejected")
    doc = db.get(DocDocument, version.document_id)
    if not svc.created:
        response.status_code = 200  # identical bytes already ingested
    if version.status in ("rejected", "failed"):
        raise Problem(422, version.error_code or "PROCESSING_FAILED", "Document could not be processed",
                      version_id=version.public_id)
    return _version_view(version, doc)


@router.get("/documents/{document_id}", response_model=list[VersionView])
def document_versions(document_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    doc = db.query(DocDocument).filter_by(public_id=document_id).first()
    if doc is None or doc.workspace_id not in _member_workspaces(db, user):
        raise NOT_FOUND
    versions = db.query(DocVersion).filter_by(document_id=doc.id).order_by(DocVersion.version_no.desc()).all()
    return [_version_view(v, doc) for v in versions]


@router.get("/documents/versions/{version_id}/segments")
def version_segments(version_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user),
                     limit: int = Query(default=50, ge=1, le=200), after_seq: int = Query(default=0, ge=0)):
    v = db.query(DocVersion).filter_by(public_id=version_id).first()
    if v is None or v.workspace_id not in _member_workspaces(db, user):
        raise NOT_FOUND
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
    try:
        results = retrieval.search(db, workspace_id=workspace_id, decision_id=decision_id, query=body.query,
                                   k=body.k, mode=body.mode)
    except ValueError as exc:
        raise Problem(422, "INVALID_QUERY", "Invalid query", str(exc))
    return {"items": [e.to_dict() for e in results]}
