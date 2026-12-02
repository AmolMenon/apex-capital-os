"""Job API for callers (routes, scripts): enqueue, get, list, cancel.

Every operation is scoped to the caller's workspace memberships: a job in a
workspace the user does not belong to is indistinguishable from a missing job.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from typing import Optional

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from agent_runtime.agent import AgentRegistry, default_registry, run_termination_hook
from agent_runtime.common import TERMINAL, record_event, utcnow
from agent_runtime.errors import IdempotencyConflict, InvalidAgentInput, JobNotFound
from db.models import AgentJob, Decision, WorkspaceMembership


def _canonical(data: dict) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


class JobService:
    def __init__(self, db, registry: Optional[AgentRegistry] = None, clock=utcnow):
        self.db = db
        self.registry = registry or default_registry()
        self.clock = clock

    # ------------------------------------------------------------------ access
    def _workspaces(self, user) -> set[int]:
        return {w for (w,) in self.db.query(WorkspaceMembership.workspace_id)
                .filter(WorkspaceMembership.user_id == user.id).all()}

    def _decision_workspace(self, user, decision_id: int) -> int:
        decision = self.db.query(Decision).filter(Decision.id == decision_id).first()
        if decision is None or decision.workspace_id is None or decision.workspace_id not in self._workspaces(user):
            raise JobNotFound("decision not found")
        return decision.workspace_id

    # ------------------------------------------------------------------ operations
    def enqueue(self, user, agent_name: str, payload: dict, *, decision_id: int,
                idempotency_key: Optional[str] = None, commit: bool = True) -> AgentJob:
        """Create a queued job. With commit=False the job is only flushed, so a caller
        can make it atomic with its own writes (e.g. a document version)."""
        agent = self.registry.get(agent_name)
        workspace_id = self._decision_workspace(user, decision_id)
        try:
            inp = agent.input_model.model_validate(payload)
        except ValidationError as exc:
            fields = sorted({".".join(map(str, e["loc"])) or "<root>" for e in exc.errors()})
            raise InvalidAgentInput(f"invalid input for {agent_name}: {fields}") from None
        input_json = _canonical(inp.model_dump(mode="json"))
        input_hash = hashlib.sha256(f"{agent_name}|{decision_id}|{input_json}".encode()).hexdigest()
        if idempotency_key is not None and not (1 <= len(idempotency_key) <= 200):
            raise InvalidAgentInput("idempotency key must be 1-200 characters")

        if idempotency_key:
            existing = self._by_key(workspace_id, idempotency_key)
            if existing is not None:
                return self._same_or_conflict(existing, input_hash)

        now = self.clock()
        job = AgentJob(public_id=str(uuid.uuid4()), workspace_id=workspace_id, decision_id=decision_id,
                       created_by=user.id, agent_name=agent.name, agent_version=agent.version,
                       input_json=input_json, input_hash=input_hash, idempotency_key=idempotency_key,
                       status="queued", attempts=0, max_attempts=agent.max_attempts, run_after=now,
                       input_tokens=0, output_tokens=0, created_at=now, updated_at=now)
        self.db.add(job)
        try:
            self.db.flush()
        except IntegrityError:
            # Lost a race with a concurrent enqueue using the same key.
            self.db.rollback()
            existing = self._by_key(workspace_id, idempotency_key)
            if existing is None:
                raise
            return self._same_or_conflict(existing, input_hash)
        record_event(self.db, job, "enqueued", f"user:{user.id}", now, agent=agent.name,
                     agent_version=agent.version, idempotent=bool(idempotency_key))
        if commit:
            self.db.commit()
        else:
            self.db.flush()
        return job

    def get(self, user, job_public_id: str) -> AgentJob:
        job = self.db.query(AgentJob).filter(AgentJob.public_id == job_public_id).first()
        if job is None or job.workspace_id not in self._workspaces(user):
            raise JobNotFound("job not found")
        return job

    def workspace_for_decision(self, user, decision_id: int) -> int:
        return self._decision_workspace(user, decision_id)

    def find_idempotent(self, user, decision_id: int, key: str) -> Optional[AgentJob]:
        return self._by_key(self._decision_workspace(user, decision_id), key)

    def list_for_decision(self, user, decision_id: int, limit: Optional[int] = None,
                          before_id: Optional[int] = None) -> list[AgentJob]:
        workspace_id = self._decision_workspace(user, decision_id)
        q = (self.db.query(AgentJob)
             .filter(AgentJob.workspace_id == workspace_id, AgentJob.decision_id == decision_id))
        if before_id is not None:
            q = q.filter(AgentJob.id < before_id)
        q = q.order_by(AgentJob.id.desc())
        return q.limit(limit).all() if limit else q.all()

    def cancel(self, user, job_public_id: str) -> AgentJob:
        job = self.get(user, job_public_id)
        job = self.db.query(AgentJob).filter(AgentJob.id == job.id).with_for_update().one()
        now = self.clock()
        if job.status in TERMINAL:
            self.db.rollback()
            return job
        if job.status == "queued":
            job.status, job.finished_at, job.error_code = "cancelled", now, "CANCELLED"
            record_event(self.db, job, "cancelled", f"user:{user.id}", now, while_status="queued")
            run_termination_hook(self.registry, self.db, job, "cancelled")
        elif job.cancel_requested_at is None:
            job.cancel_requested_at = now
            record_event(self.db, job, "cancel_requested", f"user:{user.id}", now)
        job.updated_at = now
        self.db.commit()
        return job

    # ------------------------------------------------------------------ internals
    def _by_key(self, workspace_id, key):
        return (self.db.query(AgentJob)
                .filter(AgentJob.workspace_id == workspace_id, AgentJob.idempotency_key == key).first())

    @staticmethod
    def _same_or_conflict(existing: AgentJob, input_hash: str) -> AgentJob:
        if existing.input_hash != input_hash:
            raise IdempotencyConflict("idempotency key already used with a different request")
        return existing
