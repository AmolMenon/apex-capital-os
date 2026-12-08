"""Analyst exclusion of data-room documents (doc_exclusions, insert-only; the latest row per document wins).

An excluded document stays stored with all its versions, and citations made before the exclusion still resolve, but
from then on it is not searched, scanned or listed for analysis (docintel/retrieval.py), and its financial facts are
not used by the finance engine, the diligence ledger or the IC report (finance/ingest_store.py). Restoring it is a
new 'include' row with a reason."""
from __future__ import annotations

from typing import Optional

from agent_runtime.common import utcnow
from db.models import DocDocument, DocExclusion


def excluded_ids(db, workspace_id: int, document_ids=None) -> set[int]:
    q = db.query(DocExclusion).filter(DocExclusion.workspace_id == workspace_id)
    if document_ids is not None:
        ids = list(document_ids)
        if not ids:
            return set()
        q = q.filter(DocExclusion.document_id.in_(ids))
    latest: dict[int, str] = {}
    for e in q.order_by(DocExclusion.id):
        latest[e.document_id] = e.action
    return {d for d, a in latest.items() if a == "exclude"}


def state(db, doc: DocDocument) -> Optional[dict]:
    e = (db.query(DocExclusion).filter_by(workspace_id=doc.workspace_id, document_id=doc.id)
         .order_by(DocExclusion.id.desc()).first())
    if e is None:
        return None
    return {"excluded": e.action == "exclude", "reason": e.reason, "actor_id": e.actor_id,
            "at": e.created_at.isoformat() + "Z"}


def set_excluded(db, doc: DocDocument, excluded: bool, reason: str, actor_id: Optional[int]) -> DocExclusion:
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("a reason is required")
    row = DocExclusion(workspace_id=doc.workspace_id, document_id=doc.id, action="exclude" if excluded else "include",
                       reason=reason[:2000], actor_id=actor_id, created_at=utcnow())
    db.add(row)
    db.flush()
    return row
