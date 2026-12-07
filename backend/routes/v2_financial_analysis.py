"""v2 financial analysis API: deterministic calculations over ingested facts and versioned analyst models.

Every stored calculation carries its inputs and their sources, formula and formula version, assumptions, period,
currency, engine version, timestamp and validation status. Runs and model versions are append-only: re-running
creates a new run, editing a model creates a new version.

Tenant-scoped (non-members get 404). Viewers read; Founder accounts have no access.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from core.problems import Problem
from db import models as m
from db.database import get_db
from diligence import policy
from docintel.service import DocumentNotFound, decision_workspace, member_workspaces
from finance.engine import service as S
from finance.engine.core import ENGINE_VERSION, EngineInputError, plain

router = APIRouter()
NOT_FOUND = Problem(404, "NOT_FOUND", "Not found")


def _decision(db, user, decision_id: int, action: str = "read") -> m.Decision:
    try:
        decision_workspace(db, user, decision_id)
    except DocumentNotFound:
        raise NOT_FOUND
    if not policy.allowed(user, "read" if action == "read" else "start"):
        raise Problem(403, "FORBIDDEN", "Your role does not permit this action")
    return db.get(m.Decision, decision_id)


def _engine_error(e: EngineInputError) -> Problem:
    return Problem(422, "INVALID_FINANCIAL_INPUT", "The engine cannot compute from these inputs", str(e))


class ModelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    name: str = Field("default", max_length=120)
    inputs: dict[str, Any]
    notes: Optional[str] = Field(None, max_length=5000)


class PreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    inputs: dict[str, Any]


@router.get("/financial-engine")
def engine_info(user: m.User = Depends(get_current_active_user)):
    if not policy.allowed(user, "read"):
        raise Problem(403, "FORBIDDEN", "Your role does not permit this action")
    from finance.engine import unit_economics as UE
    return {"engine_version": ENGINE_VERSION, "model_kinds": list(m.FIN_MODEL_KINDS),
            "cm_definitions": {k: {"label": d.label, "version": d.version, "cm1_deducts": list(d.cm1),
                                   "cm2_deducts": list(d.cm2), "cm3_deducts": list(d.cm3), "note": d.note}
                               for k, d in UE.DEFINITIONS.items()},
            "model_default": dict(UE.MODEL_DEFAULT),
            "returns_basis": "gross of fees, carry and taxes"}


@router.post("/decisions/{decision_id}/financial-analysis/run", status_code=201)
def run_analysis(decision_id: int, user: m.User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    decision = _decision(db, user, decision_id, "write")
    run = S.run_fact_analysis(db, decision, user.id)
    db.commit()
    return S.run_view(db, run)


@router.get("/decisions/{decision_id}/financial-analysis")
def latest_analysis(decision_id: int, user: m.User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    _decision(db, user, decision_id)
    run = (db.query(m.FinCalcRun).filter_by(decision_id=decision_id, kind="fact_analysis")
           .order_by(m.FinCalcRun.id.desc()).first())
    return {"run": S.run_view(db, run) if run else None}


@router.get("/decisions/{decision_id}/financial-analysis/runs")
def list_runs(decision_id: int, kind: Optional[str] = Query(None), limit: int = Query(50, ge=1, le=200),
              user: m.User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    _decision(db, user, decision_id)
    q = db.query(m.FinCalcRun).filter_by(decision_id=decision_id)
    if kind:
        q = q.filter_by(kind=kind)
    return {"items": [{"id": r.public_id, "kind": r.kind, "engine_version": r.engine_version, "status": r.status,
                       "created_at": r.created_at.isoformat(), "summary": r.summary}
                      for r in q.order_by(m.FinCalcRun.id.desc()).limit(limit)]}


@router.get("/financial-runs/{run_id}")
def get_run(run_id: str, user: m.User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    run = db.query(m.FinCalcRun).filter_by(public_id=run_id).first()
    if run is None:
        raise NOT_FOUND
    _decision(db, user, run.decision_id)
    return S.run_view(db, run)


@router.get("/financial-calculations/{calc_id}")
def get_calculation(calc_id: str, user: m.User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    if not policy.allowed(user, "read"):
        raise Problem(403, "FORBIDDEN", "Your role does not permit this action")
    out = S.calculation_view(db, set(member_workspaces(db, user)), calc_id)
    if out is None:
        raise NOT_FOUND
    return out


@router.get("/decisions/{decision_id}/fin-models")
def list_models(decision_id: int, kind: Optional[str] = Query(None), all_versions: bool = Query(False),
                user: m.User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    _decision(db, user, decision_id)
    q = db.query(m.FinModel).filter_by(decision_id=decision_id)
    if kind:
        q = q.filter_by(kind=kind)
    models = q.order_by(m.FinModel.kind, m.FinModel.name, m.FinModel.version_no.desc()).all()
    if not all_versions:
        seen, latest = set(), []
        for mm in models:
            if (mm.kind, mm.name) not in seen:
                seen.add((mm.kind, mm.name))
                latest.append(mm)
        models = latest
    return {"items": [S.model_view(mm) for mm in models]}


@router.post("/decisions/{decision_id}/fin-models", status_code=201)
def save_model(decision_id: int, body: ModelIn, user: m.User = Depends(get_current_active_user),
               db: Session = Depends(get_db)):
    decision = _decision(db, user, decision_id, "write")
    try:
        model, run = S.save_model(db, decision, user.id, body.kind, body.name, body.inputs, body.notes)
    except EngineInputError as e:
        db.rollback()
        raise _engine_error(e)
    db.commit()
    return {"model": S.model_view(model), "run": S.run_view(db, run)}


@router.get("/fin-models/{model_id}")
def get_model(model_id: str, user: m.User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    mm = db.query(m.FinModel).filter_by(public_id=model_id).first()
    if mm is None:
        raise NOT_FOUND
    _decision(db, user, mm.decision_id)
    run = db.query(m.FinCalcRun).filter_by(model_id=mm.id).order_by(m.FinCalcRun.id.desc()).first()
    return {"model": S.model_view(mm), "run": S.run_view(db, run) if run else None}


@router.post("/decisions/{decision_id}/fin-models/preview")
def preview_model(decision_id: int, body: PreviewIn, user: m.User = Depends(get_current_active_user),
                  db: Session = Depends(get_db)):
    """Compute without storing anything (for what-if editing)."""
    decision = _decision(db, user, decision_id, "write")
    if body.kind not in m.FIN_MODEL_KINDS:
        raise _engine_error(EngineInputError(f"unknown model kind {body.kind}"))
    try:
        S._check_fact_refs(db, decision.id, body.inputs)

        def resolve(k, n):
            mm = S.latest_model(db, decision.id, k, n)
            return mm.inputs if mm else None
        calcs = S.compute_model(body.kind, body.inputs, resolve)
    except EngineInputError as e:
        raise _engine_error(e)
    sections: dict[str, list] = {}
    for sec, c in calcs:
        sections.setdefault(sec, []).append(c.as_dict())
    return {"stored": False, "engine_version": ENGINE_VERSION, "sections": plain(sections)}
