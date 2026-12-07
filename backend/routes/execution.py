import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

import db.models as db_models
from auth.dependencies import require_decision_access, require_decision_write
from db.database import get_db
from db.models import Decision

router = APIRouter()


class ActionPlanCreate(BaseModel):
    title: Optional[str] = None
    milestones: List[Dict[str, Any]] = Field(default_factory=list)


class ArchiveRequest(BaseModel):
    lessons_learned: List[str] = Field(default_factory=list)


@router.post("/{decision_id}/action-plans")
def create_action_plan(
    decision_id: int,
    plan_in: Optional[ActionPlanCreate] = Body(default=None),
    db: Session = Depends(get_db),
    decision: Decision = Depends(require_decision_write),
):
    # Previously labelled "MOCK AI" and always returned two fixed milestones.
    # The plan now contains exactly what the user supplies.
    plan_in = plan_in or ActionPlanCreate()
    plan = db_models.ActionPlan(
        decision_id=decision_id,
        title=plan_in.title or f"Execution Plan for {decision.title}",
        status="Pending",
        milestones_json=json.dumps(plan_in.milestones),
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return plan


@router.post("/{decision_id}/archive")
def archive_decision_and_learn(
    decision_id: int,
    actual_outcome: str,
    body: Optional[ArchiveRequest] = Body(default=None),
    db: Session = Depends(get_db),
    decision: Decision = Depends(require_decision_write),
):
    # Previously stored a hard-coded prediction ("Investigate further (from
    # Debate)") and lesson ("Initial assumptions were correct.").
    latest_run = (
        db.query(db_models.ReasoningRun)
        .filter_by(decision_id=decision_id, status="Completed")
        .order_by(db_models.ReasoningRun.start_time.desc())
        .first()
    )
    predicted = None
    if latest_run and latest_run.output_json:
        try:
            predicted = json.loads(latest_run.output_json).get("synthesis", {}).get("recommendation")
        except (ValueError, AttributeError):
            predicted = None

    memory = db_models.InstitutionalMemory(
        decision_id=decision_id,
        predicted_outcome=predicted,
        actual_outcome=actual_outcome,
        lessons_learned_json=json.dumps((body or ArchiveRequest()).lessons_learned),
    )
    db.add(memory)
    decision.status = "Archived"
    db.commit()
    db.refresh(memory)
    return memory
