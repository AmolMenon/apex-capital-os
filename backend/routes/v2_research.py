"""v2 governed research API (M5): the connector catalogue, research runs, the research source register, analyst
review of sources, and recording of claims whose document finished ingesting after collection.

Tenant-scoped (non-members get 404). Viewers read; starting runs and reviewing sources need the "start" permission;
archived deals are read-only. Only implemented connectors run; live connectors are refused by the fetcher until live
collection is approved, and every run is bounded by a budget and the deal's research spending cap.
"""
from __future__ import annotations

from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from core.problems import Problem
from db import models as m
from db.database import SessionLocal, get_db
from research import connectors as K
from research import service as RS
from routes.v2_deals import NOT_FOUND, _decision

router = APIRouter()


class RunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connector: str = Field(max_length=40)
    query: dict[str, Any]
    max_items: int = Field(20, ge=1, le=50)
    budget_usd: float = Field(0.0, ge=0)


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["accepted", "rejected", "reopened"]
    reason: str = Field(min_length=5, max_length=2000)


def _problem(e: RS.ResearchError):
    return Problem(e.status, e.code, e.title, e.detail or None)


def _source(db, user, sid: str, action: str = "read") -> m.ResearchSource:
    s = db.query(m.ResearchSource).filter_by(public_id=sid).first()
    if s is None:
        raise NOT_FOUND
    _decision(db, user, s.decision_id, action)
    return s


@router.get("/research/connectors")
def list_connectors(user: m.User = Depends(get_current_active_user)):
    return {"items": K.CATALOG}


@router.get("/decisions/{decision_id}/research-runs")
def list_runs(decision_id: int, user: m.User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    _decision(db, user, decision_id)
    runs = db.query(m.ResearchRun).filter_by(decision_id=decision_id).order_by(m.ResearchRun.id.desc()).all()
    return {"items": [RS.run_view(r) for r in runs], "spent_usd": str(RS.spent_on_deal(db, decision_id))}


@router.post("/decisions/{decision_id}/research-runs", status_code=201)
def start_run(decision_id: int, body: RunIn, user: m.User = Depends(get_current_active_user),
              db: Session = Depends(get_db)):
    decision = _decision(db, user, decision_id, "write")
    try:
        run = RS.start_run(db, decision, user, body.connector, body.query, max_items=body.max_items,
                           budget_usd=body.budget_usd, db_factory=SessionLocal)
    except RS.ResearchError as e:
        db.rollback()
        raise _problem(e)
    return RS.run_view(run)


@router.get("/research-runs/{run_id}")
def get_run(run_id: str, user: m.User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    run = db.query(m.ResearchRun).filter_by(public_id=run_id).first()
    if run is None:
        raise NOT_FOUND
    _decision(db, user, run.decision_id)
    srcs = db.query(m.ResearchSource).filter_by(run_id=run.id).order_by(m.ResearchSource.id).all()
    return {**RS.run_view(run), "sources": [RS.source_view(db, s) for s in srcs]}


@router.get("/decisions/{decision_id}/research-sources")
def list_sources(decision_id: int, status: Optional[str] = Query(None),
                 source_type: Optional[str] = Query(None), user: m.User = Depends(get_current_active_user),
                 db: Session = Depends(get_db)):
    _decision(db, user, decision_id)
    q = db.query(m.ResearchSource).filter_by(decision_id=decision_id)
    if status:
        q = q.filter(m.ResearchSource.status == status)
    if source_type:
        q = q.filter(m.ResearchSource.source_type == source_type)
    return {"items": [RS.source_view(db, s) for s in q.order_by(m.ResearchSource.id.desc()).all()]}


@router.get("/research-sources/{source_id}")
def get_source(source_id: str, user: m.User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    return RS.source_view(db, _source(db, user, source_id))


@router.post("/research-sources/{source_id}/review", status_code=201)
def review_source(source_id: str, body: ReviewIn, user: m.User = Depends(get_current_active_user),
                  db: Session = Depends(get_db)):
    s = _source(db, user, source_id, "write")
    try:
        RS.review(db, s, user, body.action, body.reason)
    except RS.ResearchError as e:
        db.rollback()
        raise _problem(e)
    db.commit()
    return RS.source_view(db, s)


@router.post("/research-sources/{source_id}/claims")
def record_pending_claims(source_id: str, user: m.User = Depends(get_current_active_user),
                          db: Session = Depends(get_db)):
    s = _source(db, user, source_id, "write")
    ids = RS.record_pending_claims(db, s)
    db.commit()
    return {"recorded": len(ids), "source": RS.source_view(db, s)}
