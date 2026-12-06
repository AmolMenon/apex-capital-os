"""Document revisions: what happened to the evidence when a document changed.

When a new version of a data-room document arrives, statements whose quoted text is unchanged
keep their evidence (it stays tied to the version it was first quoted from, with the exact
location in the new version found here), statements whose quoted text changed get a new version
citing the new document version, and nothing is deleted. This module makes that comparable:

  compare(db, ws, decision, document, from_version, to_version) ->
    for every piece of evidence quoted from the old version:
      unchanged  the same quote occurs verbatim in the new version (its new location is given)
      changed    the statement has a later version quoting the new document version
                 (old and new quote and value are given)
      missing    the quote no longer occurs and no later version re-establishes the statement
    plus segment-level counts (unchanged / changed or removed / added) and the source revision
    chain (ev_sources.supersedes_source_id).
"""
from __future__ import annotations

from db.models import DocDocument, DocSegment, DocVersion, EvEvidence, EvSource, EvStatement, EvStatementVersion
from evidence.store import EvidenceStore


def _norm(t: str) -> str:
    return " ".join((t or "").lower().split())


class RevisionNotFound(LookupError):
    pass


def compare(db, workspace_id: int, decision_id: int, document_public_id: str, from_no: int, to_no: int) -> dict:
    doc = db.query(DocDocument).filter_by(public_id=document_public_id, workspace_id=workspace_id,
                                          decision_id=decision_id).first()
    if doc is None:
        raise RevisionNotFound("document")
    vs = {v.version_no: v for v in db.query(DocVersion).filter_by(document_id=doc.id)
          .filter(DocVersion.version_no.in_((from_no, to_no)))}
    if from_no not in vs or to_no not in vs or from_no == to_no:
        raise RevisionNotFound("version")
    old, new = vs[from_no], vs[to_no]
    segs = lambda v: db.query(DocSegment).filter_by(version_id=v.id).order_by(DocSegment.seq).all()  # noqa: E731
    old_segs, new_segs = segs(old), segs(new)
    old_h, new_h = {s.text_sha256 for s in old_segs}, {s.text_sha256 for s in new_segs}
    sources = {s.document_version_id: s for s in db.query(EvSource).filter(
        EvSource.workspace_id == workspace_id, EvSource.document_version_id.in_((old.id, new.id)))}
    src_old, src_new = sources.get(old.id), sources.get(new.id)
    store = EvidenceStore(db, workspace_id, decision_id)
    items = []
    if src_old is not None:
        rows = (db.query(EvEvidence, EvStatementVersion, EvStatement)
                .join(EvStatementVersion, EvStatementVersion.id == EvEvidence.version_id)
                .join(EvStatement, EvStatement.id == EvStatementVersion.statement_id)
                .filter(EvEvidence.workspace_id == workspace_id, EvEvidence.source_id == src_old.id)
                .order_by(EvStatement.id, EvStatementVersion.version_no).all())
        seen = set()
        cur = store.latest_many({st.id for _, _, st in rows})
        for e, v, st in rows:
            key = (st.id, e.quote)
            if key in seen or not e.quote:
                continue
            seen.add(key)
            q = _norm(e.quote)
            found = next((s for s in new_segs if q in _norm(s.text)), None)
            later = None
            if src_new is not None:
                later = (db.query(EvStatementVersion).join(EvEvidence, EvEvidence.version_id == EvStatementVersion.id)
                         .filter(EvStatementVersion.statement_id == st.id,
                                 EvStatementVersion.version_no > v.version_no, EvEvidence.source_id == src_new.id)
                         .order_by(EvStatementVersion.version_no).first())
            item = {"statement": st.public_id, "key": st.stmt_key, "kind": st.kind,
                    "old": {"version": v.version_no, "quote": e.quote, "location": e.anchor_label,
                            "value": _val(v)},
                    "current_version": cur[st.id].version_no if st.id in cur else None}
            if later is not None and (found is None or _val(later) != _val(v)):
                le = next(x for x in store.evidence_of([later.id])[later.id] if x.source_id == src_new.id)
                item.update(status="changed", new={"version": later.version_no, "quote": le.quote,
                                                   "location": le.anchor_label, "value": _val(later)})
            elif found is not None:
                item.update(status="unchanged", new={"location": found.anchor_label, "segment_id": found.id})
            else:
                item.update(status="missing", new=None)
            items.append(item)
    return {"document": doc.public_id, "filename": doc.filename,
            "from": {"version": old.version_no, "content_sha256": old.content_sha256,
                     "source": src_old.public_id if src_old else None},
            "to": {"version": new.version_no, "content_sha256": new.content_sha256,
                   "source": src_new.public_id if src_new else None,
                   "supersedes_source": (db.get(EvSource, src_new.supersedes_source_id).public_id
                                         if src_new is not None and src_new.supersedes_source_id else None)},
            "identical_bytes": old.content_sha256 == new.content_sha256,
            "segments": {"unchanged": len(old_h & new_h), "changed_or_removed": len(old_h - new_h),
                         "added": len(new_h - old_h)},
            "evidence": items,
            "summary": {s: sum(i["status"] == s for i in items) for s in ("unchanged", "changed", "missing")}}


def _val(v):
    return None if v.value_num is None else format(v.value_num.normalize(), "f")
