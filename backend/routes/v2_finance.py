"""v2 financial ingestion and normalisation API (report platform Phase 2, Step 2.1).

Ingest a data-room spreadsheet version into normalised reported facts; read the facts, the tables,
the ingestion issues and the unresolved (unmapped) labels; record analyst label mappings and the
deal's normalisation settings (fiscal year end, ...). Nothing here selects figures of record,
reconciles or calculates metrics (later steps).

Authenticated; scoped to the caller's workspaces (another tenant's deal is indistinguishable from a
missing one). Roles: diligence/policy.py (Viewer read-only, Founder no access). Every write is
append-only and records who made it and why.
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from blobstore import BlobStoreError
from core.problems import Problem
from db.database import get_db
from db.models import DocDocument, DocVersion, FinFact, FinIngestIssue, FinTable
from diligence import policy
from docintel.service import DocumentNotFound, DocumentService, decision_workspace
from finance import extract as X
from finance import taxonomy as T
from finance.ingest import SUPPORTED
from finance.ingest_store import FinanceIngestStore, MappingError
from finance.policy import ATTESTABLE_TAX, BARE_YEAR

router = APIRouter()
NOT_FOUND = Problem(404, "NOT_FOUND", "Not found")


def _iso(dt):
    return dt.isoformat() + "Z" if dt else None


def _store(db, user, decision_id: int, action: str = "read") -> FinanceIngestStore:
    try:
        ws = decision_workspace(db, user, decision_id)
    except DocumentNotFound:
        raise NOT_FOUND
    if not policy.allowed(user, "read" if action == "read" else "start"):
        raise Problem(403, "FORBIDDEN", "Your role does not permit this action on financial data")
    return FinanceIngestStore(db, ws, decision_id)


def _num(v):
    if v is None:
        return None
    s = format(v, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def fact_view(f: FinFact, filename: Optional[str] = None, document_id: Optional[str] = None) -> dict:
    return {"id": f.public_id, "fact_key": f.fact_key, "version": f.version_no, "status": f.status, "basis": f.basis,
            "line_item": f.line_item, "dimension": ({"kind": f.dimension_kind, "value": f.dimension_value,
                                                     "channel_type": f.channel_type} if f.dimension_kind else None),
            "unit_kind": f.unit_kind, "value_stated": _num(f.value_stated), "value": _num(f.value_normalised),
            "scale": {"factor": f.scale_factor, "source": f.scale_source},
            "precision": {"value": _num(f.precision), "source": f.precision_source},
            "currency": {"code": f.currency, "source": f.currency_source}, "tax_treatment": f.tax_treatment,
            "sign_convention": f.sign_convention,
            "period": {"type": f.period_type, "start": f.period_start.isoformat() if f.period_start else None,
                       "end": f.period_end.isoformat() if f.period_end else None, "fiscal_year": f.fiscal_year,
                       "label": f.column_label},
            "entity_scope": f.entity_scope, "accounting_basis": f.accounting_basis, "audit_status": f.audit_status,
            "source_tier": f.source_tier, "labelled_restated": f.labelled_restated,
            "forward_looking": f.forward_looking,
            "source": {"document": filename, "document_id": document_id, "cell": f.cell_ref, "row_label": f.row_label, "raw": f.raw_text,
                       "number_format": f.number_format, "formula": f.formula},
            "missing": f.detail.get("missing", []), "issues": f.detail.get("issue_codes", []),
            "flags": f.detail.get("flags", []), "mapping_method": f.detail.get("mapping_method"),
            "section": f.detail.get("section"), "recorded_at": _iso(f.created_at)}


def issue_view(i: FinIngestIssue) -> dict:
    return {"id": i.public_id, "code": i.code, "severity": i.severity, "sheet": i.sheet, "location": i.location,
            "detail": i.detail, "fact_key": i.fact_key}


# ------------------------------------------------------------------ ingest
class IngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: str = Field(min_length=1, max_length=36)
    version: Optional[int] = Field(default=None, ge=1)


@router.post("/decisions/{decision_id}/finance/ingest")
def ingest(decision_id: int, body: IngestRequest, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    store = _store(db, user, decision_id, "write")
    doc = db.query(DocDocument).filter_by(public_id=body.document_id, workspace_id=store.ws,
                                          decision_id=decision_id).first()
    if doc is None:
        raise NOT_FOUND
    q = db.query(DocVersion).filter_by(document_id=doc.id, status="ready")
    version = (q.filter_by(version_no=body.version).first() if body.version
               else q.order_by(DocVersion.version_no.desc()).first())
    if version is None:
        raise Problem(409, "VERSION_NOT_READY", "No processed version of this document is available")
    if (version.format or "") not in SUPPORTED:
        raise Problem(422, "UNSUPPORTED_FORMAT", "Financial ingestion reads spreadsheets (xlsx) only")
    try:
        data = DocumentService(db).store.get(store.ws, version.storage_key, version.content_sha256)
    except BlobStoreError:
        raise Problem(503, "STORAGE_UNAVAILABLE", "The stored original could not be read")
    try:
        run, created = store.ingest(version, data, f"user:{user.id}")
    except X.ExtractError as e:
        db.rollback()
        raise Problem(422, "UNREADABLE_SPREADSHEET", f"The spreadsheet could not be read ({e.args[0]})")
    db.commit()
    return {"run": run.public_id, "created": created, "document": doc.public_id, "version": version.version_no,
            "engine_version": run.engine_version, "taxonomy_version": run.taxonomy_version,
            "summary": {k: v for k, v in run.summary.items() if k != "issue_keys"}}


# ------------------------------------------------------------------ reads
@router.get("/decisions/{decision_id}/finance/facts")
def facts(decision_id: int, status: Optional[str] = None, line_item: Optional[str] = None,
          document_id: Optional[str] = None, limit: int = Query(default=1000, ge=1, le=5000),
          db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    store = _store(db, user, decision_id)
    docs = {d.id: d for d in db.query(DocDocument).filter_by(decision_id=decision_id, workspace_id=store.ws)}
    items = []
    for f in store.current_facts():
        d = docs.get(f.document_id)
        if (status and f.status != status) or (line_item and f.line_item != line_item) or \
                (document_id and (d is None or d.public_id != document_id)):
            continue
        items.append(fact_view(f, d.filename if d else None, d.public_id if d else None))
    return {"items": items[:limit], "total": len(items)}


@router.get("/finance/facts/{public_id}/history")
def fact_history(public_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    f = db.query(FinFact).filter_by(public_id=public_id).first()
    if f is None:
        raise NOT_FOUND
    store = _store(db, user, f.decision_id)
    if f.workspace_id != store.ws:
        raise NOT_FOUND
    rows = (db.query(FinFact).filter_by(decision_id=f.decision_id, fact_key=f.fact_key)
            .order_by(FinFact.version_no).all())
    doc = db.get(DocDocument, f.document_id)
    return {"fact_key": f.fact_key, "versions": [fact_view(r, doc.filename, doc.public_id) for r in rows]}


@router.get("/decisions/{decision_id}/finance/issues")
def issues(decision_id: int, severity: Optional[str] = None, code: Optional[str] = None,
           db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    store = _store(db, user, decision_id)
    items = [issue_view(i) for i in store.current_issues()
             if (not severity or i.severity == severity) and (not code or i.code == code)]
    return {"items": items, "total": len(items)}


@router.get("/decisions/{decision_id}/finance/unmapped")
def unmapped(decision_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    store = _store(db, user, decision_id)
    items = store.unresolved()
    return {"items": items, "total": len(items),
            "note": "Labels carrying values that no taxonomy alias or analyst mapping covers. Map, ignore or "
                    "leave them; nothing is mapped by similarity."}


@router.get("/decisions/{decision_id}/finance/tables")
def tables(decision_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    store = _store(db, user, decision_id)
    out = []
    for r in store.latest_runs():
        for t in db.query(FinTable).filter_by(document_version_id=r.document_version_id).order_by(FinTable.id):
            out.append({"id": t.public_id, "document_version": r.document_version_id, "ref": t.ref, "kind": t.kind,
                        "statement_type": t.statement_type, "statement_type_basis": t.statement_type_basis,
                        "header": t.header, "hints": t.hints, "cells": len(t.cells)})
    return {"items": out, "total": len(out)}


@router.get("/finance/taxonomy")
def taxonomy(user=Depends(get_current_active_user)):
    return {"version": T.TAXONOMY_VERSION,
            "line_items": [{"id": li.id, "unit_kind": li.unit_kind, "nature": li.nature, "role": li.role,
                            "aliases": list(li.aliases)} for li in T.LINE_ITEMS],
            "channel_types": sorted(set(T.CHANNELS.values()))}


# ------------------------------------------------------------------ analyst controls
class MappingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=1, max_length=500)
    action: Literal["map", "ignore", "clear"]
    line_item: Optional[str] = Field(default=None, max_length=60)
    channel: Optional[str] = Field(default=None, max_length=200)
    channel_type: Optional[str] = Field(default=None, max_length=30)
    reason: str = Field(min_length=3, max_length=2000)


@router.post("/decisions/{decision_id}/finance/label-mappings", status_code=201)
def add_mapping(decision_id: int, body: MappingRequest, db: Session = Depends(get_db),
                user=Depends(get_current_active_user)):
    store = _store(db, user, decision_id, "write")
    try:
        row = store.add_mapping(body.label, body.action, user.id, body.reason, body.line_item, body.channel,
                                body.channel_type)
    except MappingError as e:
        db.rollback()
        raise Problem(422, "INVALID_MAPPING", str(e))
    db.commit()
    return {"id": row.public_id, "label_norm": row.label_norm, "version": row.version_no, "action": row.action,
            "line_item": row.line_item, "applies": "at the next ingestion of each document"}


class TaxAttestation(BaseModel):
    """The analyst attests that a document's revenue lines, where the document does not say, are stated net of
    GST / indirect taxes. treatment=None withdraws the attestation. Applies at the next ingestion of the document."""
    model_config = ConfigDict(extra="forbid")
    document_id: str = Field(min_length=1, max_length=36)
    treatment: Optional[Literal[ATTESTABLE_TAX]] = None  # type: ignore[valid-type]


class PolicyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fiscal_year_end_month: Optional[int] = Field(default=None, ge=1, le=12)
    bare_year: Optional[Literal[BARE_YEAR]] = None  # type: ignore[valid-type]
    default_currency: Optional[str] = Field(default=None, pattern=r"^[A-Z]{3}$")
    tax_attestation: Optional[TaxAttestation] = None
    reason: str = Field(min_length=3, max_length=2000)


@router.get("/decisions/{decision_id}/finance/policy")
def get_policy(decision_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    store = _store(db, user, decision_id)
    row, pol = store.policy(create=False)
    return {"kind": "normalisation", "version": row.version_no if row else 0,
            "status": row.status if row else "placeholder", "body": pol.body(),
            "note": "placeholder = built-in default, not an approved setting; confirm the fiscal year end per deal"}


@router.post("/decisions/{decision_id}/finance/policy", status_code=201)
def set_policy(decision_id: int, body: PolicyRequest, db: Session = Depends(get_db),
               user=Depends(get_current_active_user)):
    store = _store(db, user, decision_id, "write")
    changes = {k: v for k, v in body.model_dump(exclude={"reason", "tax_attestation"}).items() if v is not None}
    if body.tax_attestation is not None:
        att = body.tax_attestation
        if db.query(DocDocument.id).filter_by(public_id=att.document_id, decision_id=decision_id).first() is None:
            raise Problem(404, "DOCUMENT_NOT_FOUND", "No such document in this deal")
        current = dict(store.policy(create=False)[1].tax_attestations)
        if att.treatment is None:
            current.pop(att.document_id, None)
        else:
            current[att.document_id] = att.treatment
        changes["tax_attestations"] = current
    try:
        row = store.set_policy(changes, user.id, body.reason)
    except ValueError as e:
        db.rollback()
        raise Problem(422, "INVALID_POLICY", str(e))
    db.commit()
    return {"version": row.version_no, "status": row.status, "body": row.body,
            "applies": "at the next ingestion of each document"}
