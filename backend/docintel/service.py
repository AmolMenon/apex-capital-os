"""Document ingestion: tenant check, size limit, content-hash versioning and
dedupe, safe detection, parsing, anchored segment storage, embeddings, status.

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
from core.config import settings
from db.models import Decision, DocDocument, DocSegment, DocVersion, WorkspaceMembership
from docintel import errors as E
from docintel.detect import detect
from docintel.embeddings import get_embedder
from docintel.parsers import parse

logger = logging.getLogger("apex.docintel")
_UNSAFE_NAME = re.compile(r"[\x00-\x1f\x7f/\\]")


class DocumentNotFound(Exception):
    pass


def safe_filename(filename: Optional[str]) -> str:
    name = os.path.basename((filename or "").replace("\\", "/"))
    name = _UNSAFE_NAME.sub("", name).strip()[:255]
    return name or "document"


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
    def __init__(self, db, clock=utcnow, embedder=None):
        self.db = db
        self.clock = clock
        self.embedder = embedder or get_embedder()
        self.created = False  # whether the last ingest() created a new version

    def ingest(self, user, decision_id: int, filename: str, data: bytes) -> DocVersion:
        workspace_id = decision_workspace(self.db, user, decision_id)
        if len(data) > settings.DOCINTEL_MAX_BYTES:
            raise E.DocumentRejected(E.TOO_LARGE)  # refused before anything is stored
        name = safe_filename(filename)
        digest = hashlib.sha256(data).hexdigest()
        doc = self._document(workspace_id, decision_id, name, user.id)
        self.created = False
        existing = self.db.query(DocVersion).filter_by(document_id=doc.id, content_sha256=digest).first()
        if existing is not None:
            return existing  # same bytes already ingested: idempotent
        now = self.clock()
        next_no = (self.db.query(func.max(DocVersion.version_no)).filter_by(document_id=doc.id).scalar() or 0) + 1
        version = DocVersion(public_id=str(uuid.uuid4()), document_id=doc.id, workspace_id=workspace_id,
                             version_no=next_no, content_sha256=digest, size_bytes=len(data), status="processing",
                             created_by=user.id, created_at=now)
        self.db.add(version)
        try:
            self.db.commit()
        except IntegrityError:  # concurrent upload of the same bytes
            self.db.rollback()
            return self.db.query(DocVersion).filter_by(document_id=doc.id, content_sha256=digest).one()
        self.created = True
        self._process(version, doc, data, name)
        return version

    # ------------------------------------------------------------------ internals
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

    def _process(self, version: DocVersion, doc: DocDocument, data: bytes, name: str) -> None:
        try:
            fmt = detect(data, name)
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
        for seq, seg in enumerate(result.segments, start=1):
            self.db.add(DocSegment(
                version_id=version.id, document_id=doc.id, workspace_id=version.workspace_id,
                decision_id=doc.decision_id, seq=seq, kind=seg.kind, anchor=seg.anchor,
                anchor_label=seg.anchor_label[:200], text=seg.text, table_data=seg.table_data,
                text_sha256=hashlib.sha256(seg.text.encode()).hexdigest(),
                embedding=self.embedder.embed(seg.text), created_at=now))
        version.parser, version.unit_count, version.segment_count = result.parser, result.unit_count, len(result.segments)
        version.details, version.embedding_model = result.details, self.embedder.name
        doc.updated_at = now
        self._finish(version, "ready", None)
        logger.info("doc version %s ready format=%s units=%d segments=%d", version.public_id, version.format,
                    result.unit_count, len(result.segments))

    def _finish(self, version: DocVersion, status: str, code: Optional[str]) -> None:
        version.status, version.error_code, version.processed_at = status, code, self.clock()
        self.db.commit()
        if code:
            logger.info("doc version %s %s code=%s", version.public_id, status, code)
