"""v2 risk register API: list the register with rule suggestions, add, edit (optimistic locking), change status
(closing or accepting needs a reason), and adopt a rule suggestion into the register.

Rule suggestions are computed from the financial engine, market sizing, the competitor register and consumer
evidence; they are never stored until an analyst adopts one. Tenant-scoped (non-members get 404). Viewers read;
Founder accounts have no access; archived deals are read-only.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from db import models as m
from db.database import get_db
from deals import risks as R
from routes.v2_deals import NOT_FOUND, _decision, _run

router = APIRouter()


class RiskFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Optional[str] = Field(None, max_length=300)
    category: Optional[str] = None
    description: Optional[str] = Field(None, max_length=10000)
    likelihood: Optional[str] = None
    impact: Optional[str] = None
    mitigation: Optional[str] = Field(None, max_length=10000)
    owner_user_id: Optional[int] = None
    evidence: Optional[list[dict[str, Any]]] = None


class RiskUpdate(RiskFields):
    expected_version: Optional[int] = None


class StatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str
    reason: Optional[str] = Field(None, max_length=2000)
    expected_version: Optional[int] = None


class AdoptIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rule: str = Field(max_length=120)


def _risk(db, user, risk_id: str, action: str = "read") -> tuple[m.DealRisk, m.Decision]:
    r = db.query(m.DealRisk).filter_by(public_id=risk_id).first()
    if r is None:
        raise NOT_FOUND
    return r, _decision(db, user, r.decision_id, action)


@router.get("/decisions/{decision_id}/risks")
def list_risks(decision_id: int, include_closed: bool = Query(True), user: m.User = Depends(get_current_active_user),
               db: Session = Depends(get_db)):
    return R.register(db, _decision(db, user, decision_id), include_closed)


@router.post("/decisions/{decision_id}/risks", status_code=201)
def add_risk(decision_id: int, body: RiskFields, user: m.User = Depends(get_current_active_user),
             db: Session = Depends(get_db)):
    d = _decision(db, user, decision_id, "write")
    return R.risk_view(_run(db, R.add_risk, db, d, user.id, body.model_dump(exclude_unset=True)))


@router.post("/decisions/{decision_id}/risks/adopt", status_code=201)
def adopt(decision_id: int, body: AdoptIn, user: m.User = Depends(get_current_active_user),
          db: Session = Depends(get_db)):
    d = _decision(db, user, decision_id, "write")
    return R.risk_view(_run(db, R.adopt, db, d, user.id, body.rule))


@router.get("/risks/{risk_id}")
def get_risk(risk_id: str, user: m.User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    return R.risk_view(_risk(db, user, risk_id)[0])


@router.patch("/risks/{risk_id}")
def update_risk(risk_id: str, body: RiskUpdate, user: m.User = Depends(get_current_active_user),
                db: Session = Depends(get_db)):
    r, d = _risk(db, user, risk_id, "write")
    vals = body.model_dump(exclude_unset=True)
    ev = vals.pop("expected_version", None)
    return R.risk_view(_run(db, R.update_risk, db, d, user.id, r, vals, ev))


@router.post("/risks/{risk_id}/status")
def set_status(risk_id: str, body: StatusIn, user: m.User = Depends(get_current_active_user),
               db: Session = Depends(get_db)):
    r, d = _risk(db, user, risk_id, "write")
    return R.risk_view(_run(db, R.set_status, db, d, user.id, r, body.status, body.reason, body.expected_version))
