"""v2 market and competitive intelligence API: the competitor register per deal (with basis and sources), import
of competitors cited by a diligence run, the landscape summary, and market sizing (bottom-up TAM/SAM/SOM and the
challenge of a claimed market size; stored as versioned financial models of kind "market_sizing").

Tenant-scoped (non-members get 404). Viewers read; Founder accounts have no access; archived deals are read-only.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from core.problems import Problem
from db import models as m
from db.database import get_db
from finance.engine import service as FS
from finance.engine.core import EngineInputError
from market import service as MS
from routes.v2_deals import NOT_FOUND, _decision, _run

router = APIRouter()


class CompetitorFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Optional[str] = Field(None, max_length=200)
    website: Optional[str] = Field(None, max_length=300)
    category: Optional[str] = Field(None, max_length=120)
    business_model: Optional[str] = Field(None, max_length=40)
    hq_country: Optional[str] = Field(None, max_length=80)
    founded_year: Optional[int] = None
    stage: Optional[str] = Field(None, max_length=60)
    total_funding: Optional[Decimal] = None
    revenue: Optional[Decimal] = None
    revenue_period: Optional[str] = Field(None, max_length=40)
    currency: Optional[str] = None
    price_tier: Optional[str] = None
    channels: Optional[list[str]] = None
    positioning: Optional[str] = Field(None, max_length=5000)
    strengths: Optional[str] = Field(None, max_length=5000)
    weaknesses: Optional[str] = Field(None, max_length=5000)
    is_direct: Optional[bool] = None
    basis: Optional[str] = None
    sources: Optional[list[dict[str, Any]]] = None


class CompetitorUpdate(CompetitorFields):
    expected_version: Optional[int] = None


class Reason(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Optional[str] = Field(None, max_length=1000)


class SizingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field("default", max_length=120)
    inputs: dict[str, Any]
    notes: Optional[str] = Field(None, max_length=5000)


def _competitor(db, user, competitor_id: str, action: str = "read") -> tuple[m.MarketCompetitor, m.Decision]:
    c = db.query(m.MarketCompetitor).filter_by(public_id=competitor_id).first()
    if c is None:
        raise NOT_FOUND
    return c, _decision(db, user, c.decision_id, action)


@router.get("/decisions/{decision_id}/competitors")
def list_competitors(decision_id: int, include_inactive: bool = Query(False),
                     user: m.User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    return MS.landscape(db, _decision(db, user, decision_id), include_inactive)


@router.post("/decisions/{decision_id}/competitors", status_code=201)
def add_competitor(decision_id: int, body: CompetitorFields, user: m.User = Depends(get_current_active_user),
                   db: Session = Depends(get_db)):
    decision = _decision(db, user, decision_id, "write")
    c = _run(db, MS.add_competitor, db, decision, user.id, body.model_dump(exclude_unset=True))
    return MS.competitor_view(c)


@router.patch("/competitors/{competitor_id}")
def update_competitor(competitor_id: str, body: CompetitorUpdate, user: m.User = Depends(get_current_active_user),
                      db: Session = Depends(get_db)):
    c, decision = _competitor(db, user, competitor_id, "write")
    values = body.model_dump(exclude_unset=True)
    expected = values.pop("expected_version", None)
    return MS.competitor_view(_run(db, MS.update_competitor, db, decision, user.id, c, values, expected))


@router.post("/competitors/{competitor_id}/remove")
def remove_competitor(competitor_id: str, body: Reason, user: m.User = Depends(get_current_active_user),
                      db: Session = Depends(get_db)):
    c, decision = _competitor(db, user, competitor_id, "write")
    return MS.competitor_view(_run(db, MS.set_active, db, decision, user.id, c, False, body.reason))


@router.post("/competitors/{competitor_id}/restore")
def restore_competitor(competitor_id: str, user: m.User = Depends(get_current_active_user),
                       db: Session = Depends(get_db)):
    c, decision = _competitor(db, user, competitor_id, "write")
    return MS.competitor_view(_run(db, MS.set_active, db, decision, user.id, c, True, None))


@router.post("/decisions/{decision_id}/competitors/import-from-diligence")
def import_competitors(decision_id: int, user: m.User = Depends(get_current_active_user),
                       db: Session = Depends(get_db)):
    decision = _decision(db, user, decision_id, "write")
    return _run(db, MS.import_from_diligence, db, decision, user.id)


@router.get("/decisions/{decision_id}/market-sizing")
def get_sizing(decision_id: int, name: str = Query("default"), user: m.User = Depends(get_current_active_user),
               db: Session = Depends(get_db)):
    _decision(db, user, decision_id)
    model = FS.latest_model(db, decision_id, "market_sizing", name)
    if model is None:
        return {"model": None, "run": None, "claims_on_record": _claims(db, decision_id)}
    run = db.query(m.FinCalcRun).filter_by(model_id=model.id).order_by(m.FinCalcRun.id.desc()).first()
    return {"model": FS.model_view(model), "run": FS.run_view(db, run) if run else None,
            "claims_on_record": _claims(db, decision_id)}


@router.post("/decisions/{decision_id}/market-sizing", status_code=201)
def save_sizing(decision_id: int, body: SizingIn, user: m.User = Depends(get_current_active_user),
                db: Session = Depends(get_db)):
    decision = _decision(db, user, decision_id, "write")
    try:
        model, run = FS.save_model(db, decision, user.id, "market_sizing", body.name, body.inputs, body.notes)
    except EngineInputError as e:
        db.rollback()
        raise Problem(422, "INVALID_FINANCIAL_INPUT", "The engine cannot compute from these inputs", str(e))
    db.commit()
    return {"model": FS.model_view(model), "run": FS.run_view(db, run)}


def _claims(db, decision_id: int) -> list[dict]:
    """Market sizes quoted by the latest succeeded diligence run (management or third-party claims to challenge)."""
    run = (db.query(m.DiligenceRun).filter_by(decision_id=decision_id, status="succeeded")
           .order_by(m.DiligenceRun.id.desc()).first())
    if run is None:
        return []
    out = []
    for res in db.query(m.DiligenceStageResult).filter_by(run_id=run.id).order_by(m.DiligenceStageResult.seq):
        srcs = (res.output or {}).get("sources") or {}
        for s in (res.output or {}).get("market_sizes") or []:
            ev = s.get("evidence") or {}
            src = srcs.get(str(ev.get("segment_id"))) or {}
            out.append({"kind": s.get("kind"), "value": s.get("value"), "currency": s.get("currency"),
                        "geography": s.get("geography"), "year": s.get("year"), "source_type": s.get("source_type"),
                        "basis": s.get("basis"), "quote": ev.get("quote"), "segment_id": ev.get("segment_id"),
                        "filename": src.get("filename"), "run_id": run.public_id})
    return out
