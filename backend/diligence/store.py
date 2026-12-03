"""Persistence for diligence runs (tenant-scoped). Stage results are insert-only."""
from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy.exc import IntegrityError

from agent_runtime.common import utcnow
from db.models import AgentJob, DiligenceRun, DiligenceStageResult
from diligence.playbook import load_playbook

WORKFLOW_AGENT = "diligence_workflow"
ACTIVE = ("queued", "running")
TRANSITIONS = {"queued": {"running", "failed", "cancelled"}, "running": {"running", "succeeded", "failed", "cancelled"},
               "failed": {"queued"}, "cancelled": {"queued"}, "succeeded": set()}


class RunNotFound(Exception):
    pass


class RunStateError(Exception):
    code = "RUN_STATE_CONFLICT"


def job_key(run: DiligenceRun, attempt: int) -> str:
    return f"diligence:{run.public_id}:{attempt}"


def get_run(db, run_public_id: str, *, workspace_ids: set[int] | None = None, workspace_id: int | None = None,
            decision_id: int | None = None, lock: bool = False) -> DiligenceRun:
    q = db.query(DiligenceRun).filter(DiligenceRun.public_id == run_public_id)
    if lock:
        q = q.with_for_update()
    run = q.first()
    if run is None or (workspace_ids is not None and run.workspace_id not in workspace_ids) or \
            (workspace_id is not None and run.workspace_id != workspace_id) or \
            (decision_id is not None and run.decision_id != decision_id):
        raise RunNotFound("run not found")   # same answer for "absent" and "other tenant"
    return run


def stage_rows(db, run: DiligenceRun) -> list[DiligenceStageResult]:
    return (db.query(DiligenceStageResult).filter(DiligenceStageResult.run_id == run.id)
            .order_by(DiligenceStageResult.seq).all())


def create_run(db, user, decision_id: int, workspace_id: int, playbook_id: str, clock=utcnow) -> DiligenceRun:
    from agent_runtime.service import JobService

    pb = load_playbook(playbook_id)
    now = clock()
    run = DiligenceRun(public_id=str(uuid.uuid4()), workspace_id=workspace_id, decision_id=decision_id,
                       playbook_id=pb.id, playbook_version=pb.version, status="queued", created_by=user.id,
                       created_at=now, updated_at=now)
    db.add(run)
    db.flush()
    job = JobService(db, clock=clock).enqueue(user, WORKFLOW_AGENT, {"run_id": run.public_id},
                                              decision_id=decision_id, idempotency_key=job_key(run, 1), commit=False)
    run.job_id = job.id
    db.commit()
    return run


def resume_run(db, user, run: DiligenceRun, clock=utcnow) -> DiligenceRun:
    from agent_runtime.service import JobService

    run = get_run(db, run.public_id, workspace_id=run.workspace_id, lock=True)
    if run.status not in ("failed", "cancelled"):
        db.rollback()
        raise RunStateError(f"a {run.status} run cannot be resumed")
    attempt = db.query(AgentJob).filter(AgentJob.workspace_id == run.workspace_id,
                                        AgentJob.idempotency_key.like(f"diligence:{run.public_id}:%")).count() + 1
    job = JobService(db, clock=clock).enqueue(user, WORKFLOW_AGENT, {"run_id": run.public_id},
                                              decision_id=run.decision_id, idempotency_key=job_key(run, attempt),
                                              commit=False)
    run.status, run.error_code, run.job_id, run.updated_at, run.completed_at = "queued", None, job.id, clock(), None
    db.commit()
    return run


def update_run(db, run: DiligenceRun, clock=utcnow, **fields) -> None:
    status = fields.get("status")
    if status and status != run.status and status not in TRANSITIONS[run.status]:
        raise RunStateError(f"invalid run transition {run.status} -> {status}")
    for k, v in fields.items():
        if k not in ("status", "current_stage", "company_name", "recommendation", "error_code"):
            raise ValueError(k)
        setattr(run, k, v)
    run.updated_at = clock()
    if status in ("succeeded", "failed", "cancelled"):
        run.completed_at = run.updated_at


def save_stage(db, run: DiligenceRun, stage: str, seq: int, output: dict, model: Optional[str],
               clock=utcnow) -> DiligenceStageResult:
    existing = db.query(DiligenceStageResult).filter_by(run_id=run.id, stage=stage).first()
    if existing is not None:
        return existing   # a recovered worker never overwrites a completed stage
    row = DiligenceStageResult(run_id=run.id, workspace_id=run.workspace_id, stage=stage, seq=seq, output=output,
                               model=(model or "")[:120] or None, created_at=clock())
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return db.query(DiligenceStageResult).filter_by(run_id=run.id, stage=stage).one()
    return row
