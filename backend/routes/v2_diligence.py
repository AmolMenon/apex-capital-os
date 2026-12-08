"""v2 diligence workflow API (Phase 4): start a run over a decision's documents,
follow its stages, read validated stage outputs and the IC memo, resume or cancel.

Authenticated; runs are scoped to the caller's workspace memberships (another
tenant's run is indistinguishable from a missing one). Budgets are checked
before a run starts or resumes. Errors are RFC 7807.
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from agent_runtime import errors as rt
from agent_runtime.budget import BudgetExhausted, BudgetService
from agent_runtime.service import JobService
from auth.dependencies import get_current_active_user
from core.problems import Problem
from db.database import get_db
from db.models import AgentJob, Decision, DiligenceRun
from diligence import policy, store
from diligence.playbook import STAGE_ORDER, PlaybookError, available_playbooks, load_playbook
from docintel.service import DocumentNotFound, decision_workspace, member_workspaces
from routes.v2_jobs import _problem

router = APIRouter()
NOT_FOUND = Problem(404, "NOT_FOUND", "Not found")


class RunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    playbook: str = Field(default="consumer", pattern=r"^[a-z][a-z0-9_]{1,40}$")


class StageView(BaseModel):
    stage: str
    title: str
    status: Literal["completed", "running", "pending"]
    model: Optional[str] = None
    counts: dict = Field(default_factory=dict)


class RunView(BaseModel):
    id: str
    decision_id: int
    playbook: str
    status: str
    current_stage: Optional[str]
    company_name: Optional[str]
    recommendation: Optional[str]
    error_code: Optional[str]
    job_id: Optional[str]
    created_at: str
    completed_at: Optional[str]
    stages: list[StageView]


def _iso(dt):
    return dt.isoformat() + "Z" if dt else None


def _view(db, run: DiligenceRun) -> RunView:
    pb = load_playbook(run.playbook_id)
    rows = {r.stage: r for r in store.stage_rows(db, run)}
    stages = []
    for s in STAGE_ORDER:
        r = rows.get(s)
        counts = {}
        if r is not None:
            o = r.output
            counts = {k: len(o.get(k) or []) for k in ("findings", "figures", "metrics", "contradictions", "gaps",
                                                        "risks", "objections") if o.get(k)}
            counts["sources"] = len(o.get("sources") or {})
            counts["statements_rejected"] = (o.get("validation") or {}).get("statements_rejected", 0)
        stages.append(StageView(stage=s, title=pb.stage(s).title, model=r.model if r else None, counts=counts,
                                status="completed" if r else ("running" if run.current_stage == s and
                                                               run.status == "running" else "pending")))
    job = db.get(AgentJob, run.job_id) if run.job_id else None
    return RunView(id=run.public_id, decision_id=run.decision_id, playbook=f"{run.playbook_id}@{run.playbook_version}",
                   status=run.status, current_stage=run.current_stage, company_name=run.company_name,
                   recommendation=run.recommendation, error_code=run.error_code,
                   job_id=job.public_id if job else None, created_at=_iso(run.created_at),
                   completed_at=_iso(run.completed_at), stages=stages)


def _get(db, user, run_id: str, action: str = "read") -> DiligenceRun:
    try:
        run = store.get_run(db, run_id, workspace_ids=member_workspaces(db, user))
    except store.RunNotFound:
        raise NOT_FOUND
    _require(db, user, action, run)
    return run


def _require(db, user, action: str, run: DiligenceRun | None = None) -> None:
    """Interim role policy (diligence/policy.py); denials of an existing run are audited."""
    if policy.allowed(user, action):
        return
    if run is not None:
        store.record(db, run, f"user:{user.id}", "access_denied", attempted=action, role=user.role)
        db.commit()
    raise Problem(403, "FORBIDDEN", "Your role does not permit this action on diligence runs")


def _audit_read(db, user, run: DiligenceRun, what: str, **detail) -> None:
    store.record(db, run, f"user:{user.id}", what, **detail)
    db.commit()


@router.get("/diligence/playbooks")
def playbooks(user=Depends(get_current_active_user)):
    items = []
    for pid in available_playbooks():
        pb = load_playbook(pid)
        items.append({"id": pb.id, "version": pb.version, "name": pb.name, "sector": pb.sector,
                      "stages": [{"id": s.id, "title": s.title} for s in pb.stages]})
    return {"items": items}


@router.post("/decisions/{decision_id}/diligence-runs", response_model=RunView, status_code=202)
def start_run(decision_id: int, body: RunCreate, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    try:
        workspace_id = decision_workspace(db, user, decision_id)
    except DocumentNotFound:
        raise NOT_FOUND
    _require(db, user, "start")
    try:
        load_playbook(body.playbook)
    except PlaybookError:
        raise Problem(422, "UNKNOWN_PLAYBOOK", "Unknown playbook")
    try:
        BudgetService(db).ensure_available(workspace_id)
    except BudgetExhausted as exc:
        raise _problem(exc)
    from consumer_intel.diligence_bridge import snapshot_for_decision

    from diligence.ledger import market_snapshot, rejected_figures, snapshot as ledger_snapshot

    snap = snapshot_for_decision(db, workspace_id, decision_id)
    ledger = ledger_snapshot(db, workspace_id, decision_id)
    markets = market_snapshot(db, decision_id)
    rejected = rejected_figures(db, workspace_id, decision_id)
    if markets or rejected:   # the analyst's market models and rejections travel with the ledger snapshot
        ledger = {**(ledger or {"version": 1, "facts": [], "withheld": [], "excluded": {}}),
                  "market_models": markets, "rejected_figures": rejected}
    from deals.service import follow_workflow

    d = db.get(Decision, decision_id)
    follow_workflow(db, d, "diligence", "diligence run started")     # committed with the run
    return _view(db, store.create_run(db, user, decision_id, workspace_id, body.playbook, consumer_snapshot=snap,
                                      ledger_snapshot=ledger))


@router.get("/decisions/{decision_id}/diligence-runs", response_model=list[RunView])
def list_runs(decision_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user),
              limit: int = Query(default=20, ge=1, le=100)):
    try:
        workspace_id = decision_workspace(db, user, decision_id)
    except DocumentNotFound:
        raise NOT_FOUND
    _require(db, user, "read")
    runs = (db.query(DiligenceRun).filter_by(workspace_id=workspace_id, decision_id=decision_id)
            .order_by(DiligenceRun.id.desc()).limit(limit).all())
    return [_view(db, r) for r in runs]


@router.get("/diligence-runs/{run_id}", response_model=RunView)
def get_run(run_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    return _view(db, _get(db, user, run_id))


@router.get("/diligence-runs/{run_id}/stages/{stage}")
def get_stage(run_id: str, stage: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    run = _get(db, user, run_id)
    if stage not in STAGE_ORDER:
        raise NOT_FOUND
    row = next((r for r in store.stage_rows(db, run) if r.stage == stage), None)
    if row is None:
        raise Problem(409, "STAGE_NOT_READY", "Stage not completed yet")
    _audit_read(db, user, run, "stage_viewed", stage=stage)
    return row.output


@router.get("/diligence-runs/{run_id}/memo")
def get_memo(run_id: str, format: Literal["json", "markdown"] = "json", db: Session = Depends(get_db),
             user=Depends(get_current_active_user)):
    run = _get(db, user, run_id)
    row = next((r for r in store.stage_rows(db, run) if r.stage == "memo"), None)
    if row is None:
        raise Problem(409, "MEMO_NOT_READY", "The memo is produced by the last stage of a completed run")
    _audit_read(db, user, run, "memo_viewed", format=format)
    if format == "markdown":
        return PlainTextResponse(row.output["memo_markdown"], media_type="text/markdown; charset=utf-8")
    return {"run_id": run.public_id, "memo": row.output["memo"], "markdown": row.output["memo_markdown"]}


@router.post("/diligence-runs/{run_id}/resume", response_model=RunView, status_code=202)
def resume(run_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    run = _get(db, user, run_id, "resume")
    try:
        BudgetService(db).ensure_available(run.workspace_id)
        run = store.resume_run(db, user, run)
    except BudgetExhausted as exc:
        raise _problem(exc)
    except store.RunStateError as exc:
        raise Problem(409, store.RunStateError.code, "Run cannot be resumed", str(exc))
    return _view(db, run)


@router.post("/diligence-runs/{run_id}/cancel", response_model=RunView, status_code=202)
def cancel(run_id: str, response: Response, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    run = _get(db, user, run_id, "cancel")
    if run.status not in store.ACTIVE or run.job_id is None:
        response.status_code = 200
        return _view(db, run)
    store.record(db, run, f"user:{user.id}", "cancel_requested", status=run.status)
    db.commit()
    try:
        JobService(db).cancel(user, db.get(AgentJob, run.job_id).public_id)
    except rt.AgentRuntimeError as exc:
        raise _problem(exc)
    db.expire_all()
    return _view(db, _get(db, user, run_id))


@router.get("/diligence-runs/{run_id}/events")
def run_events(run_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    """The run's append-only audit trail (who did what, when; no content)."""
    run = _get(db, user, run_id)
    return {"items": [{"at": _iso(e.created_at), "actor": e.actor, "action": e.action, "detail": e.detail}
                      for e in store.events(db, run)]}


# --------------------------------------------------------------------------- specialists (M6)
class ReviewPointAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["resolved", "accepted", "reopened"]
    reason: str = Field(min_length=5, max_length=2000)


@router.get("/diligence-runs/{run_id}/specialists")
def list_specialists(run_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    """The five specialist reports of a run (summaries), built from its validated, checkpointed stages."""
    from specialists import service as SP

    run = _get(db, user, run_id)
    reps = SP.reports(db, run)
    return {"run_id": run.public_id, "items": [SP.summary(reps[k]) for k in reps]}


@router.get("/diligence-runs/{run_id}/specialists/{key}")
def get_specialist(run_id: str, key: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    from specialists import service as SP

    run = _get(db, user, run_id)
    reps = SP.reports(db, run)
    if key not in reps:
        raise NOT_FOUND
    return reps[key].model_dump(mode="json")


@router.post("/diligence-runs/{run_id}/specialists/{key}/review-points", status_code=201)
def act_on_review_point(run_id: str, key: str, body: ReviewPointAction, point: str = Query(..., max_length=200),
                        db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    """Resolve, accept (a known risk the IC takes) or reopen a review point, with a reason (append-only)."""
    from specialists import service as SP

    run = _get(db, user, run_id, "start")
    try:
        rep = SP.act(db, run, user, key, point, body.action, body.reason)
    except SP.SpecialistError as e:
        db.rollback()
        raise Problem(e.status, e.code, e.title)
    store.record(db, run, f"user:{user.id}", "specialist_review_point", specialist=key, point=point,
                 review_action=body.action)
    db.commit()
    return rep.model_dump(mode="json")
