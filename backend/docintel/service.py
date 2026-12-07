"""Document ingestion: tenant check, size limit, content-hash versioning and
dedupe, safe detection, parsing, anchored segment storage, embeddings, status.

Two modes (settings.STORAGE_BACKEND):
* "none" (default, Phase 3A): the upload is parsed synchronously; no original
  is kept, so the version cannot be reprocessed later.
* "local" / "s3" (Phase 3B): the original is written once to the object store,
  the version is created 'queued' together with a durable ingestion job (one
  transaction), and the agent worker processes it (document_ingestion agent).
  Stored originals can be reprocessed into a new version without re-upload.

Version states: queued -> processing -> ready | failed | rejected; a transient
storage fault on a non-final attempt returns the version to queued for retry.
Segments and the 'ready' status are committed in one transaction, so a crash
never leaves a partial version; the database enforces the transitions and the
immutability of evidence (migration d0e1f2a3b4c5).

Never logs document content: only ids, formats, counts, codes and hashes.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import uuid
from typing import Optional

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from agent_runtime.common import utcnow
from agent_runtime.errors import RetryableAgentError
from blobstore import (BlobIntegrityError, BlobNotFound, BlobStoreError, get_blob_store, original_key,
                       storage_enabled)
from core.config import settings
from db.models import (AgentJob, Decision, DocClassification, DocDocument, DocSegment, DocVersion,
                       WorkspaceMembership)
from docintel import errors as E
from docintel.classify import classify
from docintel.detect import detect
from docintel.embeddings import get_embedder
from docintel.parsers import parse

logger = logging.getLogger("apex.docintel")
_UNSAFE_NAME = re.compile(r"[\x00-\x1f\x7f/\\]")
INGESTION_AGENT = "document_ingestion"
TERMINAL = ("ready", "failed", "rejected")
PENDING = ("queued", "processing")


class DocumentNotFound(Exception):
    pass


class StorageDisabled(Exception):
    code = "STORAGE_DISABLED"


class OriginalNotStored(Exception):
    code = "ORIGINAL_NOT_STORED"


class IngestionRetry(RetryableAgentError):
    code = "STORAGE_UNAVAILABLE"


def ingest_job_key(version_public_id: str) -> str:
    return f"ingest:{version_public_id}"


def safe_filename(filename: Optional[str]) -> str:
    name = os.path.basename((filename or "").replace("\\", "/"))
    name = _UNSAFE_NAME.sub("", name).strip()[:255]
    return name or "document"


def member_workspaces(db, user) -> set[int]:
    return {w for (w,) in db.query(WorkspaceMembership.workspace_id).filter_by(user_id=user.id).all()}


def decision_workspace(db, user, decision_id: int) -> int:
    """Workspace of a decision the user is a member of; otherwise DocumentNotFound."""
    decision = db.query(Decision).filter(Decision.id == decision_id).first()
    if decision is None or decision.workspace_id is None:
        raise DocumentNotFound("decision not found")
    member = db.query(WorkspaceMembership).filter_by(user_id=user.id, workspace_id=decision.workspace_id).first()
    if member is None:
        raise DocumentNotFound("decision not found")
    return decision.workspace_id


class DocumentService:
    def __init__(self, db, clock=utcnow, embedder=None, store=None):
        self.db = db
        self.clock = clock
        self._embedder = embedder
        self._store = store
        self.created = False  # whether the last ingest()/reprocess() created a new version
        self.job: Optional[AgentJob] = None  # ingestion job of the last created version

    @property
    def embedder(self):
        if self._embedder is None:
            self._embedder = get_embedder()
        return self._embedder

    @property
    def store(self):
        if self._store is None:
            self._store = get_blob_store()
        return self._store

    # ------------------------------------------------------------------ upload
    def ingest(self, user, decision_id: int, filename: str, data: bytes) -> DocVersion:
        workspace_id = decision_workspace(self.db, user, decision_id)
        if len(data) > settings.DOCINTEL_MAX_BYTES:
            raise E.DocumentRejected(E.TOO_LARGE)  # refused before anything is stored
        name = safe_filename(filename)
        digest = hashlib.sha256(data).hexdigest()
        doc = self._document(workspace_id, decision_id, name, user.id)
        self.created, self.job = False, None
        existing = self._upload_of(doc.id, digest)
        if existing is not None:
            return existing  # same bytes already uploaded: idempotent
        if storage_enabled():
            return self._ingest_stored(user, doc, data, digest)
        version = self._new_version(doc, digest, len(data), user.id, status="processing")
        try:
            self.db.commit()
        except IntegrityError:  # concurrent upload of the same bytes
            self.db.rollback()
            return self._upload_of(doc.id, digest)
        self.created = True
        self._process(version, doc, data)
        return version

    def _ingest_stored(self, user, doc: DocDocument, data: bytes, digest: str) -> DocVersion:
        key = original_key(doc.workspace_id, doc.public_id, digest)
        self.store.put(doc.workspace_id, key, data, digest)  # write-once; BlobStoreError -> caller
        version = self._new_version(doc, digest, len(data), user.id, status="queued", storage_key=key)
        try:
            self.db.flush()
            self.job = self._enqueue(user, version, doc)
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            return self._upload_of(doc.id, digest)
        self.created = True
        logger.info("doc version %s queued for ingestion job=%s", version.public_id, self.job.public_id)
        return version

    # ------------------------------------------------------------------ reprocess
    def reprocess(self, user, version_public_id: str) -> DocVersion:
        """New version re-derived from the stored original of `version_public_id`
        (e.g. after a parser or embedding-model change). Idempotent while pending."""
        src = self.db.query(DocVersion).filter_by(public_id=version_public_id).first()
        if src is None or src.workspace_id not in member_workspaces(self.db, user):
            raise DocumentNotFound("version not found")
        if not storage_enabled():
            raise StorageDisabled("document storage is not enabled")
        if src.storage_key is None:
            raise OriginalNotStored("this version's original was not stored")
        self.created, self.job = False, None
        pending = (self.db.query(DocVersion)
                   .filter(DocVersion.document_id == src.document_id, DocVersion.content_sha256 == src.content_sha256,
                           DocVersion.reprocess_of_id.isnot(None), DocVersion.status.in_(PENDING))
                   .order_by(DocVersion.id).first())
        if pending is not None:
            return pending
        doc = self.db.get(DocDocument, src.document_id)
        version = self._new_version(doc, src.content_sha256, src.size_bytes, user.id, status="queued",
                                    storage_key=src.storage_key, reprocess_of_id=src.id)
        self.db.flush()
        self.job = self._enqueue(user, version, doc)
        self.db.commit()
        self.created = True
        logger.info("doc version %s queued: reprocess of %s job=%s", version.public_id, src.public_id,
                    self.job.public_id)
        return version

    # ------------------------------------------------------------------ worker side
    def process_stored(self, workspace_id: int, decision_id: int, version_public_id: str, *,
                       attempt: int, max_attempts: int) -> DocVersion:
        """Ingest a stored original (called by the document_ingestion agent). Safe to
        re-run: a version that already reached a final state is returned unchanged."""
        version = self._lock(workspace_id, version_public_id)
        doc = self.db.get(DocDocument, version.document_id) if version is not None else None
        if version is None or doc is None or doc.decision_id != decision_id:
            self.db.rollback()
            raise DocumentNotFound("version not found")
        if version.status in TERMINAL:
            self.db.rollback()
            return version
        if version.status == "queued":
            version.status, version.error_code = "processing", None
            self.db.commit()
            # Re-lock for the rest of the work: a second worker that recovers this job
            # (expired lease) waits here, then sees the final state.
            version = self._lock(workspace_id, version_public_id)
            if version.status in TERMINAL:
                self.db.rollback()
                return version
        try:
            data = self.store.get(workspace_id, version.storage_key, version.content_sha256)
        except BlobIntegrityError:
            logger.error("doc version %s: stored original failed its integrity check", version.public_id)
            self._finish(version, "failed", "INTEGRITY_MISMATCH")
            return version
        except BlobNotFound:
            self._finish(version, "failed", "ORIGINAL_MISSING")
            return version
        except BlobStoreError as exc:
            if exc.retryable and attempt < max_attempts:
                version.status, version.error_code = "queued", "STORAGE_UNAVAILABLE"
                self.db.commit()
                raise IngestionRetry("object storage unavailable; retry scheduled") from None
            self._finish(version, "failed", "STORAGE_UNAVAILABLE")
            return version
        self._process(version, doc, data)
        return version

    def abandon(self, workspace_id: int, version_public_id: str, code: str) -> None:
        """Mark a pending version failed when its ingestion job ended without
        finishing it (attempts exhausted, crash loop, cancellation). Caller commits."""
        version = (self.db.query(DocVersion)
                   .filter_by(public_id=version_public_id, workspace_id=workspace_id).with_for_update().first())
        if version is not None and version.status in PENDING:
            version.status, version.error_code, version.processed_at = "failed", code, self.clock()
            logger.info("doc version %s failed code=%s", version.public_id, code)

    # ------------------------------------------------------------------ internals
    def _lock(self, workspace_id, version_public_id) -> Optional[DocVersion]:
        return (self.db.query(DocVersion).populate_existing()
                .filter_by(public_id=version_public_id, workspace_id=workspace_id).with_for_update().first())

    def _upload_of(self, document_id: int, digest: str) -> Optional[DocVersion]:
        return (self.db.query(DocVersion)
                .filter_by(document_id=document_id, content_sha256=digest, reprocess_of_id=None).first())

    def _new_version(self, doc, digest, size, user_id, *, status, storage_key=None, reprocess_of_id=None):
        next_no = (self.db.query(func.max(DocVersion.version_no)).filter_by(document_id=doc.id).scalar() or 0) + 1
        version = DocVersion(public_id=str(uuid.uuid4()), document_id=doc.id, workspace_id=doc.workspace_id,
                             version_no=next_no, content_sha256=digest, size_bytes=size, status=status,
                             storage_key=storage_key, reprocess_of_id=reprocess_of_id, created_by=user_id,
                             created_at=self.clock())
        self.db.add(version)
        return version

    def _enqueue(self, user, version: DocVersion, doc: DocDocument) -> AgentJob:
        from agent_runtime.service import JobService

        return JobService(self.db, clock=self.clock).enqueue(
            user, INGESTION_AGENT, {"version_id": version.public_id}, decision_id=doc.decision_id,
            idempotency_key=ingest_job_key(version.public_id), commit=False)

    def _document(self, workspace_id, decision_id, name, user_id) -> DocDocument:
        doc = self.db.query(DocDocument).filter_by(decision_id=decision_id, filename=name).first()
        if doc is not None:
            return doc
        now = self.clock()
        doc = DocDocument(public_id=str(uuid.uuid4()), workspace_id=workspace_id, decision_id=decision_id,
                          filename=name, created_by=user_id, created_at=now, updated_at=now)
        self.db.add(doc)
        try:
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            doc = self.db.query(DocDocument).filter_by(decision_id=decision_id, filename=name).one()
        return doc

    def _process(self, version: DocVersion, doc: DocDocument, data: bytes) -> None:
        try:
            fmt = detect(data, doc.filename)
            version.format = fmt
            result = parse(fmt, data)
            if not result.segments:
                raise E.DocumentRejected(E.NO_TEXT, "no extractable text (scanned documents need OCR)")
            if len(result.segments) > settings.DOCINTEL_MAX_SEGMENTS:
                raise E.DocumentRejected(E.TOO_COMPLEX, "too many segments")
        except E.DocumentRejected as rejected:
            self._finish(version, "rejected" if rejected.code not in (E.MALFORMED, E.NO_TEXT) else "failed",
                         rejected.code)
            return
        except Exception as exc:  # parser bug or unexpected input: recorded, never surfaced verbatim
            logger.warning("doc version %s parser error type=%s", version.public_id, type(exc).__name__)
            self._finish(version, "failed", "PARSER_ERROR")
            return
        now = self.clock()
        embedder = self.embedder
        vectors = embedder.embed_many([seg.text for seg in result.segments])
        for seq, (seg, vec) in enumerate(zip(result.segments, vectors), start=1):
            self.db.add(DocSegment(
                version_id=version.id, document_id=doc.id, workspace_id=version.workspace_id,
                decision_id=doc.decision_id, seq=seq, kind=seg.kind, anchor=seg.anchor,
                anchor_label=seg.anchor_label[:200], text=seg.text, table_data=seg.table_data,
                text_sha256=hashlib.sha256(seg.text.encode()).hexdigest(), embedding=vec, created_at=now))
        self.db.flush()  # segments first: the database only accepts them while the version is processing
        version.parser, version.unit_count, version.segment_count = result.parser, result.unit_count, len(result.segments)
        version.details, version.embedding_model = result.details, embedder.name
        c = classify(doc.filename, version.format, (seg.text for seg in result.segments))
        self.db.add(DocClassification(
            public_id=str(uuid.uuid4()), workspace_id=version.workspace_id, decision_id=doc.decision_id,
            document_id=doc.id, version_id=version.id, doc_type=c["doc_type"], method="rules",
            confidence=c["confidence"], detail={k: c[k] for k in ("rules", "alternatives", "score", "classifier_version")},
            created_at=now))
        doc.updated_at = now
        self._finish(version, "ready", None)  # one commit: segments + ready, never a partial version
        logger.info("doc version %s ready format=%s units=%d segments=%d", version.public_id, version.format,
                    result.unit_count, len(result.segments))

    def _finish(self, version: DocVersion, status: str, code: Optional[str]) -> None:
        version.status, version.error_code, version.processed_at = status, code, self.clock()
        self.db.commit()
        if code:
            logger.info("doc version %s %s code=%s", version.public_id, status, code)


def current_classification(db, doc: DocDocument, version: Optional[DocVersion]) -> Optional[dict]:
    """The analyst's latest override for the document, else the rules result for the given version."""
    from docintel.classify import DOC_TYPES

    row = (db.query(DocClassification).filter_by(document_id=doc.id, method="analyst")
           .order_by(DocClassification.id.desc()).first())
    if row is None and version is not None:
        row = (db.query(DocClassification).filter_by(version_id=version.id, method="rules")
               .order_by(DocClassification.id.desc()).first())
    if row is None:
        return None
    return {"doc_type": row.doc_type, "label": DOC_TYPES.get(row.doc_type, row.doc_type), "method": row.method,
            "confidence": row.confidence, "detail": row.detail, "created_at": row.created_at.isoformat(),
            "created_by": row.created_by}


def classify_override(db, user, doc: DocDocument, doc_type: str, reason: str) -> DocClassification:
    from docintel.classify import DOC_TYPES

    if doc_type not in DOC_TYPES:
        raise ValueError(doc_type)
    latest = (db.query(DocVersion).filter_by(document_id=doc.id).order_by(DocVersion.version_no.desc()).first())
    row = DocClassification(public_id=str(uuid.uuid4()), workspace_id=doc.workspace_id, decision_id=doc.decision_id,
                            document_id=doc.id, version_id=latest.id if latest else None, doc_type=doc_type,
                            method="analyst", confidence=None, detail={"reason": reason}, created_by=user.id,
                            created_at=utcnow())
    db.add(row)
    db.commit()
    return row
