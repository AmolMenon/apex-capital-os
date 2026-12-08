"""v2 evidence store and completeness API (report platform Phase 1).

Analysts can trace any statement to its sources, correct its classification, verify,
reject or dispute it, comment, add missing information and their own conclusions, link and
unlink statements, read the coverage matrix, mark a requirement not applicable, and read the
prioritised information request list.

Nothing is overwritten: every change is a new statement version and/or an audit event, and the
original extraction stays readable. Authenticated; scoped to the caller's workspaces (another
tenant's data is indistinguishable from missing data). Roles: diligence/policy.py (Viewer
read-only, Founder no access).
"""
from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from core.problems import Problem
from db.database import get_db
from db.models import DiligenceRun, EvLink, EvSource, EvStatement
from diligence import policy
from docintel.service import DocumentNotFound, decision_workspace, member_workspaces
from evidence import classify as C
from evidence import coverage as COV
from evidence.store import CorrectionMismatch, EvidenceStore

router = APIRouter()
NOT_FOUND = Problem(404, "NOT_FOUND", "Not found")
ANALYST_RELATIONS = ("supports", "contradicts", "derived_from", "corroborates", "risk_basis", "challenges",
                     "mitigates", "related")


def _iso(dt):
    return dt.isoformat() + "Z" if dt else None


def _require(user, action: str) -> None:
    if not policy.allowed(user, "read" if action == "read" else "start"):
        raise Problem(403, "FORBIDDEN", "Your role does not permit this action on the evidence store")


def _deal(db, user, decision_id: int, action: str = "read") -> EvidenceStore:
    try:
        ws = decision_workspace(db, user, decision_id)
    except DocumentNotFound:
        raise NOT_FOUND
    _require(user, action)
    return EvidenceStore(db, ws, decision_id)


def _statement(db, user, public_id: str, action: str = "read") -> tuple[EvidenceStore, EvStatement]:
    st = db.query(EvStatement).filter_by(public_id=public_id).first()
    if st is None or st.workspace_id not in member_workspaces(db, user):
        raise NOT_FOUND
    _require(user, action)
    return EvidenceStore(db, st.workspace_id, st.decision_id), st


def _version_view(store: EvidenceStore, v, evidence) -> dict:
    return {"version": v.version_no, "text": v.text,
            "value": None if v.value_num is None else format(v.value_num.normalize(), "f"), "unit": v.unit,
            "currency": v.currency, "period": v.period, "classification": v.classification,
            "verification": v.verification, "confidence": v.confidence, "lifecycle": v.lifecycle, "origin": v.origin,
            "stage": v.stage, "item_id": v.item_id, "change_reason": v.change_reason, "attributes": v.attributes,
            "recorded_at": _iso(v.created_at), "source_date": v.source_date.isoformat() if v.source_date else None,
            "created_by": v.created_by,
            "evidence": [{"source": _source_view(store.db.get(EvSource, e.source_id)), "segment_id": e.segment_id,
                          "location": e.anchor_label, "anchor": e.anchor, "quote": e.quote,
                          "quote_verified": e.quote_verified, "role": e.role} for e in evidence]}


def _source_view(s: EvSource) -> dict:
    return {"id": s.public_id, "kind": s.kind, "title": s.title, "provenance": s.provenance,
            "reliability": s.reliability, "reliability_basis": s.reliability_basis, "url": s.url,
            "source_date": s.source_date.isoformat() if s.source_date else None, "retrieved_at": _iso(s.retrieved_at)}


def _summary(st: EvStatement, v) -> dict:
    return {"id": st.public_id, "key": st.stmt_key, "kind": st.kind, "module": st.module, "subject": st.subject,
            "metric": st.metric, "period": st.period, "text": v.text if v else None,
            "classification": v.classification if v else None, "verification": v.verification if v else None,
            "confidence": v.confidence if v else None, "lifecycle": v.lifecycle if v else None,
            "version": v.version_no if v else None,
            "value": None if v is None or v.value_num is None else format(v.value_num.normalize(), "f"),
            "unit": v.unit if v else None, "version_period": v.period if v else None,
            "origin": v.origin if v else None,
            "analyst_corrected": bool(v and (v.attributes or {}).get("analyst_corrected")),
            "analyst_review_required": bool(v and (v.attributes or {}).get("analyst_review_required"))}


# ------------------------------------------------------------------ read
@router.get("/decisions/{decision_id}/statements")
def list_statements(decision_id: int, kind: Optional[str] = None, module: Optional[str] = None,
                    classification: Optional[str] = None, include_withdrawn: bool = False,
                    limit: int = Query(default=500, ge=1, le=2000), db: Session = Depends(get_db),
                    user=Depends(get_current_active_user)):
    store = _deal(db, user, decision_id)
    cur = store.latest_many()
    items = []
    for st in sorted(store.statements(), key=lambda s: s.id):
        v = cur.get(st.id)
        if (kind and st.kind != kind) or (module and st.module != module) or \
                (classification and (v is None or v.classification != classification)) or \
                (not include_withdrawn and v is not None and v.lifecycle == "withdrawn"):
            continue
        items.append(_summary(st, v))
    return {"items": items[:limit], "total": len(items)}


@router.get("/statements/{public_id}")
def trace(public_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    """Everything about one statement: every version (original extraction included) with its
    exact evidence, its relationships to other statements, and the audit trail."""
    store, st = _statement(db, user, public_id)
    from db.models import EvStatementVersion

    versions = (db.query(EvStatementVersion).filter_by(workspace_id=st.workspace_id, statement_id=st.id)
                .order_by(EvStatementVersion.version_no).all())
    ev = store.evidence_of(v.id for v in versions)
    links = store.links([st.id], active_only=False)
    gone = store.retracted_links()
    others = {s.id: s for s in db.query(EvStatement).filter(
        EvStatement.id.in_({ln.from_statement_id for ln in links} | {ln.to_statement_id for ln in links} or {0}))}
    cur = store.latest_many(others)
    return {"statement": _summary(st, versions[-1] if versions else None),
            "versions": [_version_view(store, v, ev.get(v.id, [])) for v in versions],
            "links": [{"id": ln.public_id, "relation": ln.relation,
                       "direction": "outgoing" if ln.from_statement_id == st.id else "incoming",
                       "other": _summary(others[o], cur.get(o)), "origin": ln.origin, "note": ln.note,
                       "active": ln.id not in gone, "created_at": _iso(ln.created_at)}
                      for ln in links for o in [ln.to_statement_id if ln.from_statement_id == st.id
                                                else ln.from_statement_id]],
            "events": [{"action": e.action, "actor": e.actor, "comment": e.comment, "detail": e.detail,
                        "at": _iso(e.created_at)} for e in store.events(st.id)]}


# ------------------------------------------------------------------ analyst control
class Reclassify(BaseModel):
    model_config = ConfigDict(extra="forbid")
    classification: Literal[C.CLASSES]  # type: ignore[valid-type]
    reason: str = Field(min_length=3, max_length=1000)


class Verify(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["analyst_verified", "rejected", "disputed", "unverified"]
    reason: str = Field(min_length=3, max_length=1000)


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: Optional[str] = Field(default=None, min_length=3, max_length=4000)
    value: Optional[str] = Field(default=None, max_length=40, pattern=r"^-?\d+(\.\d+)?$")
    unit: Optional[str] = Field(default=None, max_length=40)
    period: Optional[str] = Field(default=None, max_length=40)
    reason: str = Field(min_length=10, max_length=1000)


class Comment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=4000)


@router.post("/statements/{public_id}/classification")
def reclassify(public_id: str, body: Reclassify, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    store, st = _statement(db, user, public_id, "write")
    _check_class_invariants(store, st, body.classification)
    v = store.reclassify(st, user.id, body.classification, body.reason)
    db.commit()
    return _summary(st, v)


@router.post("/statements/{public_id}/verification")
def verify(public_id: str, body: Verify, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    store, st = _statement(db, user, public_id, "write")
    v = store.set_verification(st, user.id, body.status, body.reason)
    db.commit()
    return _summary(st, v)


@router.post("/statements/{public_id}/correction")
def correct(public_id: str, body: Correction, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    """Analyst correction (text, value, unit, period) as a new version; the original stays in the history."""
    store, st = _statement(db, user, public_id, "write")
    if not any(x is not None for x in (body.text, body.value, body.unit, body.period)):
        raise Problem(422, "NOTHING_TO_CORRECT", "Nothing to correct", "Give at least one of text, value, unit, period")
    try:
        v = store.correct(st, user.id, body.reason, text=body.text, value=body.value, unit=body.unit,
                          period=body.period)
    except CorrectionMismatch as e:
        raise Problem(422, "TEXT_VALUE_MISMATCH", "Text and value would disagree", str(e))
    except ValueError as e:
        raise Problem(409, "NOT_CORRECTABLE", "Statement cannot be corrected", str(e))
    db.commit()
    return _summary(st, v)


@router.post("/statements/{public_id}/comments", status_code=201)
def comment(public_id: str, body: Comment, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    store, st = _statement(db, user, public_id, "write")
    store.event("comment", f"user:{user.id}", statement=st, version=store.latest(st.id), user_id=user.id,
                comment=body.text)
    db.commit()
    return {"ok": True}


def _check_class_invariants(store: EvidenceStore, st: EvStatement, cls: str, *, links: list | None = None,
                            evidence: list | None = None) -> None:
    """A calculation must link to its inputs; an interpretation to what it rests on; a verified
    fact needs a verbatim quote from a company record."""
    if links is None:
        links = [(ln.relation, ln.from_statement_id == st.id) for ln in store.links([st.id])]
        cur = store.latest(st.id)
        evidence = store.evidence_of([cur.id]).get(cur.id, []) if cur else []
        records = [e for e in evidence if store.db.get(EvSource, e.source_id).provenance in ("record", None)
                   and e.quote_verified]
    else:
        records = [e for e in (evidence or []) if e.get("provenance") in ("record", None) and e.get("quote_verified")]
    outgoing = {rel for rel, out in links if out}
    if cls == "analyst_calculation" and "derived_from" not in outgoing:
        raise Problem(422, "CALCULATION_WITHOUT_INPUTS", "An analyst calculation must be linked to its inputs "
                                                         "(derived_from)")
    if cls == "analyst_interpretation" and not (outgoing & {"derived_from", "risk_basis"} or evidence):
        raise Problem(422, "INTERPRETATION_WITHOUT_BASIS", "An interpretation must cite evidence or link to the "
                                                           "statements it rests on")
    if cls == "verified_fact" and not records:
        raise Problem(422, "FACT_WITHOUT_RECORD", "A verified fact needs a verbatim quote from a company record")


class EvidenceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    segment_id: int
    quote: str = Field(min_length=1, max_length=2000)


class SourceIn(BaseModel):
    """A non-document source the analyst relied on (call, interview, own note)."""
    model_config = ConfigDict(extra="forbid")
    kind: Literal["interview", "reference_call", "analyst_note"]
    title: str = Field(min_length=3, max_length=300)
    source_date: Optional[date] = None


class LinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to: str = Field(pattern=r"^[0-9a-f\-]{36}$")
    relation: Literal[ANALYST_RELATIONS]  # type: ignore[valid-type]
    note: Optional[str] = Field(default=None, max_length=500)


class StatementIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(pattern=r"^[a-z][a-z_]{1,39}$")
    module: str = Field(pattern=r"^[a-z][a-z_]{1,39}$")
    subject: str = Field(default="company", max_length=200)
    metric: Optional[str] = Field(default=None, max_length=80)
    period: Optional[str] = Field(default=None, max_length=20)
    text: str = Field(min_length=3, max_length=4000)
    classification: Literal[C.CLASSES]  # type: ignore[valid-type]
    value: Optional[float] = None
    unit: Optional[str] = Field(default=None, max_length=30)
    evidence: list[EvidenceIn] = Field(default_factory=list, max_length=10)
    source: Optional[SourceIn] = None
    links: list[LinkIn] = Field(default_factory=list, max_length=20)
    reason: str = Field(min_length=3, max_length=1000)


@router.post("/decisions/{decision_id}/statements", status_code=201)
def add_statement(decision_id: int, body: StatementIn, db: Session = Depends(get_db),
                  user=Depends(get_current_active_user)):
    """Add missing information or the analyst's own conclusion. Document evidence is verified
    verbatim against the stored source; information from a call or interview is recorded with
    that source and can never be a verified fact."""
    from docintel.retrieval import SegmentNotFound, get_segment, verify_quote

    store = _deal(db, user, decision_id, "write")
    evs = []
    for e in body.evidence:
        try:
            seg = get_segment(db, workspace_id=store.ws, decision_id=decision_id, segment_id=e.segment_id)
        except SegmentNotFound:
            raise Problem(422, "UNKNOWN_SEGMENT", "Evidence must cite a segment of this deal's documents")
        if not verify_quote(db, workspace_id=store.ws, decision_id=decision_id, segment_id=e.segment_id,
                            quote=e.quote):
            raise Problem(422, "QUOTE_NOT_FOUND", "The quote does not occur verbatim in the cited segment")
        src = store.source_for_version(seg.version_id)
        evs.append({"source": src, "segment_id": e.segment_id, "anchor": seg.anchor, "anchor_label": seg.anchor_label,
                    "quote": e.quote, "quote_verified": True, "provenance": src.provenance})
    if body.source is not None:
        src = store.add_source(kind=body.source.kind, title=body.source.title, provenance="analyst",
                               reliability="medium" if body.source.kind != "analyst_note" else "low",
                               reliability_basis=f"{body.source.kind.replace('_', ' ')} recorded by an analyst; "
                                                 "not independently verified", source_date=body.source.source_date)
        evs.append({"source": src, "segment_id": None, "anchor": None, "anchor_label": body.source.title,
                    "quote": None, "quote_verified": False, "provenance": "analyst"})
    targets = {}
    for ln in body.links:
        other = db.query(EvStatement).filter_by(public_id=ln.to, workspace_id=store.ws, decision_id=decision_id).first()
        if other is None:
            raise Problem(422, "UNKNOWN_STATEMENT", "Links must point to statements of this deal")
        targets[ln.to] = other
    probe = EvStatement(id=-1)
    _check_class_invariants(store, probe, body.classification, links=[(ln.relation, True) for ln in body.links],
                            evidence=[e for e in evs if e["segment_id"] is not None])
    import uuid
    st = store.statement(f"analyst:{body.kind}:{uuid.uuid4()}", kind=body.kind, module=body.module,
                         subject=body.subject, metric=body.metric, period=body.period, created_by_kind="analyst",
                         created_by=user.id)
    ver = "analyst_verified" if body.classification == "verified_fact" else \
        C.initial_verification(body.classification, any(e["quote_verified"] for e in evs))
    v, _ = store.write(st, text_=body.text, classification=body.classification, verification=ver, origin="analyst",
                       evidence=[{k: x for k, x in e.items() if k != "provenance"} for e in evs], value=body.value,
                       unit=body.unit, period=body.period, attributes={"added_by_analyst": True},
                       change_reason=f"added by analyst: {body.reason}", created_by=user.id)
    for ln in body.links:
        link = store.link(st.id, targets[ln.to].id, ln.relation, origin="analyst", note=ln.note, created_by=user.id)
        store.event("link_added", f"user:{user.id}", statement=st, link=link, user_id=user.id, comment=ln.note)
    store.event("statement_added", f"user:{user.id}", statement=st, version=v, user_id=user.id, comment=body.reason)
    db.commit()
    return _summary(st, v)


@router.post("/statements/{public_id}/links", status_code=201)
def add_link(public_id: str, body: LinkIn, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    store, st = _statement(db, user, public_id, "write")
    other = db.query(EvStatement).filter_by(public_id=body.to, workspace_id=st.workspace_id,
                                            decision_id=st.decision_id).first()
    if other is None or other.id == st.id:
        raise Problem(422, "UNKNOWN_STATEMENT", "Links must point to another statement of this deal")
    link = store.link(st.id, other.id, body.relation, origin="analyst", note=body.note, created_by=user.id)
    if link.id in store.retracted_links():
        store.event("link_restored", f"user:{user.id}", statement=st, link=link, user_id=user.id, comment=body.note)
    elif store.link_created:          # re-adding an existing active link is not a change
        store.event("link_added", f"user:{user.id}", statement=st, link=link, user_id=user.id, comment=body.note)
    db.commit()
    return {"id": link.public_id, "relation": link.relation}


class Reason(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=3, max_length=1000)


@router.post("/evidence-links/{link_id}/retract")
def retract_link(link_id: str, body: Reason, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    link = db.query(EvLink).filter_by(public_id=link_id).first()
    if link is None or link.workspace_id not in member_workspaces(db, user):
        raise NOT_FOUND
    _require(user, "write")
    store = EvidenceStore(db, link.workspace_id, link.decision_id)
    if link.id not in store.retracted_links():
        store.event("link_retracted", f"user:{user.id}", link=link, user_id=user.id, comment=body.reason,
                    detail={"relation": link.relation})
        db.commit()
    return {"id": link.public_id, "active": False}


# ------------------------------------------------------------------ completeness
def _coverage_view(db, a) -> dict:
    return {"assessment": a.public_id, "status": a.status, "assessed_at": _iso(a.created_at), "playbook": a.playbook,
            "summary": a.summary,
            "items": [{"requirement": c.requirement_key, "workstream": c.workstream, "question": c.question,
                       "required": c.required, "materiality": c.materiality, "impact": c.impact, "status": c.status,
                       "evidence_found": c.evidence_found, "extracted": c.extracted, "verified": c.verified,
                       "contradicted": c.contradicted, "analysed": c.analysed,
                       "analyst_action_required": c.analyst_action_required, "reasons": c.reasons,
                       "answer_statements": c.answer_statements, "candidate_locations": c.candidate_locations,
                       "request": c.request} for c in COV.matrix(db, a)]}


def _playbook(db, store: EvidenceStore) -> tuple[str, Optional[DiligenceRun]]:
    run = (db.query(DiligenceRun).filter_by(workspace_id=store.ws, decision_id=store.decision_id)
           .order_by(DiligenceRun.id.desc()).first())
    return (run.playbook_id if run else "consumer"), run


@router.get("/decisions/{decision_id}/coverage")
def get_coverage(decision_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    store = _deal(db, user, decision_id)
    a = COV.latest_assessment(db, store.ws, decision_id)
    if a is None:
        pb, run = _playbook(db, store)
        a = COV.assess(db, store.ws, decision_id, pb, run=run, actor=f"user:{user.id}")
        db.commit()
    return _coverage_view(db, a)


@router.post("/decisions/{decision_id}/coverage/assess", status_code=201)
def reassess(decision_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    store = _deal(db, user, decision_id, "write")
    pb, run = _playbook(db, store)
    a = COV.assess(db, store.ws, decision_id, pb, run=run, actor=f"user:{user.id}")
    db.commit()
    return _coverage_view(db, a)


@router.post("/decisions/{decision_id}/coverage/{requirement}/not-applicable")
def not_applicable(decision_id: int, requirement: str, body: Reason, db: Session = Depends(get_db),
                   user=Depends(get_current_active_user)):
    return _override(db, user, decision_id, requirement, body, "requirement_not_applicable")


@router.post("/decisions/{decision_id}/coverage/{requirement}/reinstate")
def reinstate(decision_id: int, requirement: str, body: Reason, db: Session = Depends(get_db),
              user=Depends(get_current_active_user)):
    return _override(db, user, decision_id, requirement, body, "requirement_reinstated")


def _override(db, user, decision_id, requirement, body, action):
    from diligence.playbook import load_playbook

    store = _deal(db, user, decision_id, "write")
    pb, run = _playbook(db, store)
    if requirement not in {q.id for q in COV.requirements(load_playbook(pb))}:
        raise NOT_FOUND
    store.event(action, f"user:{user.id}", requirement_key=requirement, user_id=user.id, comment=body.reason)
    a = COV.assess(db, store.ws, decision_id, pb, run=run, actor=f"user:{user.id}")
    db.commit()
    return _coverage_view(db, a)


@router.get("/decisions/{decision_id}/information-requests")
def information_requests(decision_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    store = _deal(db, user, decision_id)
    a = COV.latest_assessment(db, store.ws, decision_id)
    if a is None:
        return {"assessment": None, "items": []}
    return {"assessment": a.public_id, "deal_status": a.status, "items": COV.information_requests(db, a)}


# ------------------------------------------------------------------ document revisions
@router.get("/decisions/{decision_id}/documents/{document_id}/evidence-comparison")
def evidence_comparison(decision_id: int, document_id: str, from_version: int = Query(ge=1),
                        to_version: int = Query(ge=1), db: Session = Depends(get_db),
                        user=Depends(get_current_active_user)):
    """What happened to every piece of evidence quoted from one version of a document when the
    next version arrived: unchanged (with its location in the new version), changed (old and new
    quote and value) or missing."""
    from evidence.revisions import RevisionNotFound, compare

    store = _deal(db, user, decision_id)
    try:
        return compare(db, store.ws, decision_id, document_id, from_version, to_version)
    except RevisionNotFound:
        raise NOT_FOUND
