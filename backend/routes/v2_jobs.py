"""v2 agent job API: create (idempotent), get, list (cursor), cancel.

Authenticated; every job is scoped to the caller's workspace memberships (a job in
another tenant is indistinguishable from a missing one). Errors are RFC 7807.
"""
from __future__ import annotations

import base64
import json
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from agent_runtime import errors as rt
from agent_runtime.budget import BudgetExhausted, BudgetService
from agent_runtime.service import JobService
from auth.dependencies import get_current_active_user
from core.problems import Problem
from db.database import get_db
from db.models import AgentJob
from diligence import policy

router = APIRouter()


class JobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent: str = Field(min_length=1, max_length=100)
    input: dict[str, Any]


class JobView(BaseModel):
    id: str
    agent: str
    agent_version: str
    decision_id: Optional[int]
    status: str
    attempts: int
    max_attempts: int
    error_code: Optional[str]
    error_message: Optional[str]
    result: Optional[dict]
    usage: dict
    created_at: str
    started_at: Optional[str]
    finished_at: Optional[str]
    cancel_requested: bool


class JobPage(BaseModel):
    items: list[JobView]
    next_cursor: Optional[str]


def _iso(dt):
    return dt.isoformat() + "Z" if dt else None


def view(job: AgentJob, user=None) -> JobView:
    """`user`: results of diligence specialists are withheld from roles that may not
    read diligence (diligence/policy.py)."""
    return JobView(id=job.public_id, agent=job.agent_name, agent_version=job.agent_version,
                   decision_id=job.decision_id, status=job.status, attempts=job.attempts,
                   max_attempts=job.max_attempts, error_code=job.error_code, error_message=job.error_message,
                   result=json.loads(job.result_json) if job.result_json and job.status == "succeeded"
                   and (user is None or not policy.is_diligence_agent(job.agent_name) or policy.allowed(user, "read"))
                   else None,
                   usage={"input_tokens": job.input_tokens, "output_tokens": job.output_tokens,
                          "cost_usd": job.cost_usd, "cost_known": job.cost_usd is not None},
                   created_at=_iso(job.created_at), started_at=_iso(job.started_at),
                   finished_at=_iso(job.finished_at), cancel_requested=job.cancel_requested_at is not None)


def _problem(exc: Exception) -> Problem:
    if isinstance(exc, rt.JobNotFound):
        return Problem(404, "NOT_FOUND", "Not found")
    if isinstance(exc, rt.IdempotencyConflict):
        return Problem(409, "IDEMPOTENCY_CONFLICT", "Idempotency key reused with a different request")
    if isinstance(exc, rt.UnknownAgent):
        return Problem(422, "UNKNOWN_AGENT", "Unknown agent")
    if isinstance(exc, rt.InvalidAgentInput):
        return Problem(422, "INVALID_INPUT", "Invalid agent input", str(exc))
    if isinstance(exc, BudgetExhausted):
        return Problem(429, "BUDGET_EXHAUSTED", "Workspace usage budget exhausted", str(exc))
    raise exc


def _encode_cursor(job_id: int) -> str:
    return base64.urlsafe_b64encode(f"j:{job_id}".encode()).decode().rstrip("=")


def _decode_cursor(cursor: str) -> int:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        prefix, value = raw.split(":", 1)
        if prefix != "j" or not value.isdigit():
            raise ValueError
        return int(value)
    except Exception:
        raise Problem(400, "INVALID_CURSOR", "Invalid cursor") from None


@router.post("/decisions/{decision_id}/jobs", response_model=JobView, status_code=202)
def create_job(decision_id: int, body: JobCreate, response: Response, db: Session = Depends(get_db),
               user=Depends(get_current_active_user),
               idempotency_key: Optional[str] = Header(default=None, max_length=200)):
    svc = JobService(db)
    try:
        BudgetService(db).ensure_available(svc.workspace_for_decision(user, decision_id))
        before = svc.find_idempotent(user, decision_id, idempotency_key) if idempotency_key else None
        if idempotency_key and idempotency_key.startswith(("ingest:", "diligence:")):
            raise rt.InvalidAgentInput("idempotency keys starting with 'ingest:' or 'diligence:' are reserved")
        if policy.is_diligence_agent(body.agent) and not policy.allowed(user, "start"):
            raise Problem(403, "FORBIDDEN", "Your role does not permit running diligence agents")
        if not getattr(svc.registry.get(body.agent), "user_enqueueable", True):
            raise rt.UnknownAgent(f"unknown agent {body.agent!r}")  # system agents are not exposed
        job = svc.enqueue(user, body.agent, body.input, decision_id=decision_id, idempotency_key=idempotency_key)
    except (rt.AgentRuntimeError, BudgetExhausted) as exc:
        raise _problem(exc)
    if before is not None and before.id == job.id:
        response.status_code = 200  # idempotent replay
    return view(job, user)


@router.get("/jobs/{job_id}", response_model=JobView)
def get_job(job_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    try:
        return view(JobService(db).get(user, job_id), user)
    except rt.AgentRuntimeError as exc:
        raise _problem(exc)


@router.get("/decisions/{decision_id}/jobs", response_model=JobPage)
def list_jobs(decision_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user),
              limit: int = Query(default=20, ge=1, le=100), cursor: Optional[str] = None):
    before_id = _decode_cursor(cursor) if cursor else None
    try:
        jobs = JobService(db).list_for_decision(user, decision_id, limit=limit + 1, before_id=before_id)
    except rt.AgentRuntimeError as exc:
        raise _problem(exc)
    page = jobs[:limit]
    nxt = _encode_cursor(page[-1].id) if len(jobs) > limit else None
    return JobPage(items=[view(j, user) for j in page], next_cursor=nxt)


@router.post("/jobs/{job_id}/cancel", response_model=JobView)
def cancel_job(job_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    try:
        svc = JobService(db)
        if policy.is_diligence_agent(svc.get(user, job_id).agent_name) and not policy.allowed(user, "cancel"):
            raise Problem(403, "FORBIDDEN", "Your role does not permit cancelling diligence agents")
        return view(svc.cancel(user, job_id), user)
    except rt.AgentRuntimeError as exc:
        raise _problem(exc)
