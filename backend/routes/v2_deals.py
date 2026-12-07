"""v2 deal workspace API: deals list and creation, profile, archive, deal team, founders and management, notes,
tasks and information requests (per deal and as a cross-deal inbox) and the activity timeline.

Tenant-scoped (non-members get 404). Viewers are read-only; Founder accounts have no access. An archived deal is
read-only except for notes and unarchiving.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from core.problems import Problem
from db import models as m
from db.database import get_db
from deals import service as D
from diligence import policy
from docintel.service import DocumentNotFound, decision_workspace, member_workspaces

router = APIRouter()
NOT_FOUND = Problem(404, "NOT_FOUND", "Not found")


def _decision(db, user, decision_id: int, action: str = "read", allow_archived: bool = False) -> m.Decision:
    try:
        decision_workspace(db, user, decision_id)
    except DocumentNotFound:
        raise NOT_FOUND
    if not policy.allowed(user, "read" if action == "read" else "start"):
        raise Problem(403, "FORBIDDEN", "Your role does not permit this action")
    decision = db.get(m.Decision, decision_id)
    if action != "read" and not allow_archived:
        p = D.profile_of(db, decision)
        if p is not None and p.archived_at is not None:
            raise Problem(409, "DEAL_ARCHIVED", "The deal is archived", "Unarchive it before making changes")
    return decision


def _run(db, fn, *args, **kwargs):
    try:
        out = fn(*args, **kwargs)
        db.commit()
        return out
    except D.DealError as e:
        db.rollback()
        raise Problem(e.status, e.code, e.title, e.detail)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProfileFields(Strict):
    company_name: Optional[str] = Field(None, max_length=200)
    legal_name: Optional[str] = Field(None, max_length=200)
    website: Optional[str] = Field(None, max_length=300)
    country: Optional[str] = Field(None, max_length=80)
    city: Optional[str] = Field(None, max_length=80)
    founded_year: Optional[int] = None
    sector: Optional[str] = Field(None, max_length=80)
    sub_sector: Optional[str] = Field(None, max_length=120)
    business_model: Optional[str] = None
    description: Optional[str] = Field(None, max_length=5000)
    stage: Optional[str] = None
    round_name: Optional[str] = Field(None, max_length=60)
    instrument: Optional[str] = Field(None, max_length=60)
    currency: Optional[str] = None
    round_size: Optional[Decimal] = None
    proposed_cheque: Optional[Decimal] = None
    pre_money_valuation: Optional[Decimal] = None
    target_ownership_pct: Optional[Decimal] = None
    lead_investor: Optional[str] = Field(None, max_length=200)
    deal_source: Optional[str] = Field(None, max_length=200)
    owner_user_id: Optional[int] = None


class DealCreate(ProfileFields):
    company_name: str = Field(..., min_length=1, max_length=200)
    title: Optional[str] = Field(None, max_length=200)
    workspace_id: Optional[int] = None


class ProfilePatch(ProfileFields):
    expected_version: Optional[int] = None


class ArchiveBody(Strict):
    reason: str = Field(..., min_length=1, max_length=2000)


class TeamBody(Strict):
    user_id: int
    role: Literal["lead", "analyst", "partner", "reviewer", "observer"] = "analyst"


class PersonBody(Strict):
    name: Optional[str] = Field(None, max_length=200)
    title: Optional[str] = Field(None, max_length=120)
    is_founder: Optional[bool] = None
    background: Optional[str] = Field(None, max_length=5000)
    profile_url: Optional[str] = Field(None, max_length=300)
    equity_pct: Optional[Decimal] = None
    basis: Optional[Literal["analyst_input", "management_claim", "verified"]] = None
    notes: Optional[str] = Field(None, max_length=5000)


class NoteBody(Strict):
    kind: Literal["note", "meeting", "call", "research", "reference_call"] = "note"
    title: Optional[str] = Field(None, max_length=200)
    body: str = Field(..., min_length=1, max_length=50000)
    supersedes: Optional[str] = None


class TaskBody(Strict):
    kind: Optional[Literal["task", "information_request"]] = None
    title: Optional[str] = Field(None, max_length=300)
    description: Optional[str] = Field(None, max_length=10000)
    status: Optional[Literal["open", "in_progress", "waiting_on_company", "done", "cancelled"]] = None
    priority: Optional[Literal["critical", "high", "medium", "low"]] = None
    workstream: Optional[str] = Field(None, max_length=40)
    assignee_id: Optional[int] = None
    due_date: Optional[str] = None
    resolution: Optional[str] = Field(None, max_length=10000)
    source_ref: Optional[str] = Field(None, max_length=120)


def _set(body: BaseModel, drop: tuple = ()) -> dict[str, Any]:
    return {k: v for k, v in body.model_dump(exclude_unset=True).items() if k not in drop}


# ------------------------------------------------------------------------------------------------------ deals
@router.get("/deals/options")
def deal_options(user=Depends(get_current_active_user)):
    """Allowed values for the deal form (stages in pipeline order, business models, roles)."""
    return {"stages": [{"key": k, "label": v} for k, v in D.STAGE_LABEL.items()],
            "business_models": list(m.DEAL_BUSINESS_MODELS), "team_roles": list(m.DEAL_TEAM_ROLES),
            "task_statuses": list(m.DEAL_TASK_STATUS), "task_priorities": list(m.DEAL_TASK_PRIORITY),
            "note_kinds": list(m.DEAL_NOTE_KINDS), "person_basis": list(m.DEAL_PERSON_BASIS)}


@router.get("/deals")
def list_deals(stage: Optional[str] = None, sector: Optional[str] = None, business_model: Optional[str] = None,
               q: Optional[str] = Query(None, max_length=200), archived: bool = False, mine: bool = False,
               db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    if not policy.allowed(user, "read"):
        raise Problem(403, "FORBIDDEN", "Your role does not permit this action")
    items = D.list_deals(db, user, stage=stage, sector=sector, business_model=business_model, q=q,
                         archived=archived, owner_id=user.id if mine else None)
    db.commit()
    by_stage: dict[str, int] = {}
    for i in items:
        by_stage[i["stage"]] = by_stage.get(i["stage"], 0) + 1
    return {"items": items, "count": len(items), "by_stage": by_stage}


@router.post("/deals", status_code=201)
def create_deal(body: DealCreate, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    if not policy.allowed(user, "start"):
        raise Problem(403, "FORBIDDEN", "Your role does not permit this action")
    values = _set(body, drop=("workspace_id",))
    decision = _run(db, D.create_deal, db, user, values, body.workspace_id)
    return D.profile_view(db, decision)


# ---------------------------------------------------------------------------------------------------- profile
@router.get("/decisions/{decision_id}/profile")
def get_profile(decision_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    return D.profile_view(db, _decision(db, user, decision_id))


@router.patch("/decisions/{decision_id}/profile")
def patch_profile(decision_id: int, body: ProfilePatch, db: Session = Depends(get_db),
                  user=Depends(get_current_active_user)):
    decision = _decision(db, user, decision_id, "write")
    changes = _set(body, drop=("expected_version",))
    _run(db, D.update_profile, db, decision, user.id, changes, body.expected_version)
    return D.profile_view(db, decision)


@router.post("/decisions/{decision_id}/archive")
def archive(decision_id: int, body: ArchiveBody, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    decision = _decision(db, user, decision_id, "write", allow_archived=True)
    _run(db, D.set_archived, db, decision, user.id, True, body.reason)
    return D.profile_view(db, decision)


@router.post("/decisions/{decision_id}/unarchive")
def unarchive(decision_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    decision = _decision(db, user, decision_id, "write", allow_archived=True)
    _run(db, D.set_archived, db, decision, user.id, False, None)
    return D.profile_view(db, decision)


# ------------------------------------------------------------------------------------------------------- team
@router.get("/decisions/{decision_id}/team")
def get_team(decision_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    decision = _decision(db, user, decision_id)
    return {"items": D.team_view(db, decision), "assignable": D.workspace_members(db, decision.workspace_id)}


@router.post("/decisions/{decision_id}/team", status_code=201)
def add_team(decision_id: int, body: TeamBody, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    decision = _decision(db, user, decision_id, "write")
    _run(db, D.add_team_member, db, decision, user.id, body.user_id, body.role)
    return {"items": D.team_view(db, decision)}


@router.post("/decisions/{decision_id}/team/{member_id}/remove")
def remove_team(decision_id: int, member_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    decision = _decision(db, user, decision_id, "write")
    _run(db, D.remove_team_member, db, decision, user.id, member_id)
    return {"items": D.team_view(db, decision)}


# ----------------------------------------------------------------------------------------------------- people
def _person(db, user, person_id: str) -> tuple[m.Decision, m.DealPerson]:
    p = db.query(m.DealPerson).filter_by(public_id=person_id).first()
    if p is None or p.workspace_id not in member_workspaces(db, user):
        raise NOT_FOUND
    return _decision(db, user, p.decision_id, "write"), p


@router.get("/decisions/{decision_id}/people")
def list_people(decision_id: int, include_inactive: bool = False, db: Session = Depends(get_db),
                user=Depends(get_current_active_user)):
    decision = _decision(db, user, decision_id)
    q = db.query(m.DealPerson).filter_by(decision_id=decision.id)
    if not include_inactive:
        q = q.filter_by(active=True)
    people = q.order_by(m.DealPerson.is_founder.desc(), m.DealPerson.id).all()
    return {"items": [D.person_view(p) for p in people]}


@router.post("/decisions/{decision_id}/people", status_code=201)
def add_person(decision_id: int, body: PersonBody, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    decision = _decision(db, user, decision_id, "write")
    return D.person_view(_run(db, D.add_person, db, decision, user.id, _set(body)))


@router.patch("/people/{person_id}")
def update_person(person_id: str, body: PersonBody, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    decision, p = _person(db, user, person_id)
    return D.person_view(_run(db, D.update_person, db, decision, user.id, p, _set(body)))


@router.post("/people/{person_id}/deactivate")
def deactivate_person(person_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    decision, p = _person(db, user, person_id)
    _run(db, D.deactivate_person, db, decision, user.id, p)
    return D.person_view(p)


# ------------------------------------------------------------------------------------------------------ notes
@router.get("/decisions/{decision_id}/notes")
def list_notes(decision_id: int, include_superseded: bool = False, db: Session = Depends(get_db),
               user=Depends(get_current_active_user)):
    return {"items": D.notes_view(db, _decision(db, user, decision_id), include_superseded)}


@router.post("/decisions/{decision_id}/notes", status_code=201)
def add_note(decision_id: int, body: NoteBody, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    decision = _decision(db, user, decision_id, "write", allow_archived=True)
    n = _run(db, D.add_note, db, decision, user.id, body.kind, body.title, body.body, body.supersedes)
    return D.note_view(n, user, False)


# ------------------------------------------------------------------------------------------------------ tasks
@router.get("/decisions/{decision_id}/tasks")
def list_tasks(decision_id: int, status: Optional[str] = None, kind: Optional[str] = None,
               include_closed: bool = True, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    decision = _decision(db, user, decision_id)
    return {"items": D.tasks_view(db, [decision.id], status=status, kind=kind, include_closed=include_closed)}


@router.post("/decisions/{decision_id}/tasks", status_code=201)
def add_task(decision_id: int, body: TaskBody, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    decision = _decision(db, user, decision_id, "write")
    return D.task_view(db, _run(db, D.add_task, db, decision, user.id, _set(body)))


@router.patch("/tasks/{task_id}")
def update_task(task_id: str, body: TaskBody, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    t = db.query(m.DealTask).filter_by(public_id=task_id).first()
    if t is None or t.workspace_id not in member_workspaces(db, user):
        raise NOT_FOUND
    decision = _decision(db, user, t.decision_id, "write")
    return D.task_view(db, _run(db, D.update_task, db, decision, user.id, t, _set(body)))


@router.get("/tasks")
def task_inbox(mine: bool = False, status: Optional[str] = None, kind: Optional[str] = None,
               include_closed: bool = False, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    """Tasks and information requests across every deal the user can see."""
    if not policy.allowed(user, "read"):
        raise Problem(403, "FORBIDDEN", "Your role does not permit this action")
    ws = member_workspaces(db, user)
    deals = {d.id: d for d in db.query(m.Decision).filter(m.Decision.workspace_id.in_(ws)).all()} if ws else {}
    items = D.tasks_view(db, deals.keys(), status=status, kind=kind, include_closed=include_closed,
                         assignee_id=user.id if mine else None)
    names = {p.decision_id: p.company_name for p in
             db.query(m.DealProfile).filter(m.DealProfile.decision_id.in_(list(deals)))} if deals else {}
    for i in items:
        i["company_name"] = names.get(i["decision_id"]) or deals[i["decision_id"]].title
    return {"items": items}


# --------------------------------------------------------------------------------------------------- activity
@router.get("/decisions/{decision_id}/activity")
def activity(decision_id: int, limit: int = Query(200, ge=1, le=1000), db: Session = Depends(get_db),
             user=Depends(get_current_active_user)):
    return {"items": D.activity_view(db, _decision(db, user, decision_id), limit)}
