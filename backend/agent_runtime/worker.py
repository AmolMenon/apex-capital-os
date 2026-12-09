"""Durable job worker (Postgres-backed queue).

* Claim: ``SELECT ... FOR UPDATE SKIP LOCKED`` on due queued jobs, or running jobs
  whose lease expired (crash recovery), so concurrent workers never share a job.
* Lease: renewed at every ``ctx.check_cancelled()``; finalisation is fenced on
  ``lease_owner`` so a worker that lost its lease cannot overwrite the outcome.
* Retry: retryable errors re-queue with exponential backoff until max_attempts.
* Cancellation: queued jobs cancel immediately; running jobs at the next check.

Run: ``python -m agent_runtime.worker`` (not deployed in Phase 2).
"""
from __future__ import annotations

import logging
import signal
import socket
import threading
import uuid
from datetime import timedelta
from typing import Callable, Optional

from sqlalchemy import or_

from agent_runtime.agent import AgentRegistry, default_registry, run_termination_hook
from agent_runtime.budget import WorkspaceBudgetGuard
from agent_runtime.common import record_event, utcnow
from agent_runtime.context import AgentContext
from agent_runtime.errors import AgentRuntimeError, InvalidAgentOutput, JobCancelled, LeaseLost
from db.models import AgentJob
from llm_gateway.errors import LLMGatewayError

logger = logging.getLogger("apex.agent_runtime")

RETRY_BASE_S = 30
RETRY_CAP_S = 1800
ERROR_MESSAGE_MAX = 300


def _error_info(exc: Exception) -> tuple[str, bool, str]:
    """(code, retryable, safe message). Messages of our own error types are written
    to be content-free; anything else is reduced to its type name."""
    if isinstance(exc, (AgentRuntimeError, LLMGatewayError)):
        return exc.code, bool(getattr(exc, "retryable", False)), str(exc)[:ERROR_MESSAGE_MAX]
    return "AGENT_FAILED", False, type(exc).__name__


class Worker:
    def __init__(self, session_factory: Callable, gateway, *, registry: Optional[AgentRegistry] = None,
                 worker_id: Optional[str] = None, lease_seconds: int = 300, clock=utcnow):
        self.session_factory = session_factory
        self.gateway = gateway
        self.registry = registry or default_registry()
        self.worker_id = worker_id or f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
        self.lease_seconds = lease_seconds
        self.clock = clock
        self.actor = f"worker:{self.worker_id}"

    # ------------------------------------------------------------------ claim
    def claim(self, db) -> Optional[AgentJob]:
        now = self.clock()
        job = (db.query(AgentJob)
               .filter(or_(
                   (AgentJob.status == "queued") & (AgentJob.run_after <= now),
                   (AgentJob.status == "running") & (AgentJob.lease_expires_at < now)))
               .order_by(AgentJob.run_after, AgentJob.id)
               .with_for_update(skip_locked=True)
               .first())
        if job is None:
            db.rollback()
            return None
        if job.status == "running":  # previous worker died or stalled
            record_event(db, job, "lease_expired", self.actor, now, previous_owner=job.lease_owner,
                         attempt=job.attempts)
        if job.cancel_requested_at is not None:
            self._finish(db, job, now, "cancelled", "CANCELLED", "cancellation requested")
            db.commit()
            return None
        if job.attempts >= job.max_attempts:
            self._finish(db, job, now, "failed", "ATTEMPTS_EXHAUSTED", "no attempts left after lease expiry")
            db.commit()
            return None
        job.status, job.attempts = "running", job.attempts + 1
        job.lease_owner, job.lease_expires_at = self.worker_id, now + timedelta(seconds=self.lease_seconds)
        job.started_at = job.started_at or now
        job.updated_at = now
        record_event(db, job, "started", self.actor, now, attempt=job.attempts)
        db.commit()
        return job

    # ------------------------------------------------------------------ run
    def run_once(self) -> bool:
        """Claim and execute at most one job. Returns True if a job was claimed."""
        db = self.session_factory()
        try:
            job = self.claim(db)
            if job is None:
                return False
            self._execute(db, job)
            return True
        finally:
            db.close()

    def run_until_idle(self, limit: int = 100) -> int:
        n = 0
        while n < limit and self.run_once():
            n += 1
        return n

    def _execute(self, db, job: AgentJob) -> None:
        agent = self.registry.get(job.agent_name)
        ctx = AgentContext(db=db, job=job, agent=agent, gateway=self.gateway, worker_id=self.worker_id,
                           clock=self.clock, lease_seconds=self.lease_seconds,
                           budget=WorkspaceBudgetGuard(self.session_factory, job.workspace_id, clock=self.clock))
        try:
            inp = agent.input_model.model_validate_json(job.input_json)
            output = agent.run(ctx, inp)
            if not isinstance(output, agent.output_model):
                raise InvalidAgentOutput(f"{agent.name} returned {type(output).__name__}")
            result = agent.output_model.model_validate(output.model_dump()).model_dump_json()
        except LeaseLost:
            logger.warning("job %s: lease lost; outcome left to the current owner", job.public_id)
            db.rollback()
            return
        except JobCancelled:
            self._complete(db, job, ctx, "cancelled", "CANCELLED", "cancelled while running")
            return
        except Exception as exc:  # noqa: BLE001 - every failure is recorded, typed and sanitised
            code, retryable, message = _error_info(exc)
            db.rollback()
            if retryable and job.attempts < job.max_attempts:
                self._retry(db, job, ctx, code, message)
            else:
                self._complete(db, job, ctx, "failed", code, message)
            return
        self._complete(db, job, ctx, "succeeded", None, None, result_json=result)

    # ------------------------------------------------------------------ outcomes (fenced)
    def _locked_owned(self, db, job) -> Optional[AgentJob]:
        row = db.query(AgentJob).filter(AgentJob.id == job.id).with_for_update().one()
        if row.status != "running" or row.lease_owner != self.worker_id:
            db.rollback()
            logger.warning("job %s: not finalised, lease no longer held", job.public_id)
            return None
        return row

    def _account(self, row, ctx) -> None:
        row.input_tokens += ctx.usage.input_tokens
        row.output_tokens += ctx.usage.output_tokens
        if ctx.cost_usd is not None:
            row.cost_usd = (row.cost_usd or 0.0) + ctx.cost_usd

    def _complete(self, db, job, ctx, status, code, message, result_json=None) -> None:
        row = self._locked_owned(db, job)
        if row is None:
            return
        now = self.clock()
        self._account(row, ctx)
        row.result_json = result_json
        self._finish(db, row, now, status, code, message)
        db.commit()

    def _retry(self, db, job, ctx, code, message) -> None:
        row = self._locked_owned(db, job)
        if row is None:
            return
        now = self.clock()
        delay = min(RETRY_CAP_S, RETRY_BASE_S * 2 ** (row.attempts - 1))
        self._account(row, ctx)
        row.status, row.run_after = "queued", now + timedelta(seconds=delay)
        row.lease_owner = row.lease_expires_at = None
        row.error_code, row.error_message, row.updated_at = code, message, now
        record_event(db, row, "retry_scheduled", self.actor, now, attempt=row.attempts, error_code=code,
                     delay_s=delay)
        db.commit()

    def _finish(self, db, row, now, status, code, message) -> None:
        row.status, row.finished_at, row.updated_at = status, now, now
        row.lease_owner = row.lease_expires_at = None
        row.error_code, row.error_message = code, message
        record_event(db, row, status, self.actor, now, attempt=row.attempts, error_code=code,
                     input_tokens=row.input_tokens, output_tokens=row.output_tokens)
        if status in ("failed", "cancelled"):
            self._terminated_hook(db, row, status)

    def _terminated_hook(self, db, row, status) -> None:
        run_termination_hook(self.registry, db, row, status)


class WorkerProcess:
    """Long-running worker: polls, runs one job at a time, stops gracefully.

    SIGTERM/SIGINT set a stop flag; the current job finishes (or reaches its next
    cancellation checkpoint) before exit, so no job is abandoned mid-write. A job
    interrupted by a hard kill is recovered by another worker when its lease expires.
    """

    def __init__(self, worker: Worker, poll_seconds: float):
        self.worker = worker
        self.poll_seconds = poll_seconds
        self._stop = threading.Event()

    def request_stop(self, *_):
        logger.info("worker %s: stop requested; finishing current job", self.worker.worker_id)
        self._stop.set()

    def install_signal_handlers(self) -> None:
        signal.signal(signal.SIGTERM, self.request_stop)
        signal.signal(signal.SIGINT, self.request_stop)

    def run(self, max_idle_polls: Optional[int] = None) -> int:
        idle = 0
        while not self._stop.is_set():
            try:
                busy = self.worker.run_once()
            except Exception:  # noqa: BLE001 - a transient DB error must not kill the process
                logger.exception("worker %s: poll failed", self.worker.worker_id)
                busy = False
            idle = 0 if busy else idle + 1
            if max_idle_polls is not None and idle >= max_idle_polls:
                break
            if not busy:
                self._stop.wait(self.poll_seconds)
        logger.info("worker %s stopped", self.worker.worker_id)
        return 0


def endpoint_tag(settings) -> str:
    """Which Anthropic endpoint this process's gateway calls ('anthropic-official' or 'anthropic-localmock') and
    the global cost cap it enforces and the pinned provider workspace (fingerprint), e.g.
    'anthropic-official-cap29.50-ws1a2b3c4d'.
    It ends the worker id, which every job event records as its actor, so the provenance of each job is auditable
    (the live-model evaluation refuses a run served by any other worker)."""
    from llm_gateway.providers.anthropic import DEFAULT_BASE_URL

    base = (getattr(settings, "ANTHROPIC_BASE_URL", None) or DEFAULT_BASE_URL).rstrip("/")
    from llm_gateway.providers.anthropic import workspace_fingerprint

    cap = getattr(settings, "LLM_GLOBAL_COST_CAP_USD", None)
    return ("anthropic-official" if base == DEFAULT_BASE_URL.rstrip("/") else "anthropic-localmock") + \
        (f"-cap{float(cap):.2f}" if cap is not None else "-capnone") + \
        f"-ws{workspace_fingerprint(getattr(settings, 'ANTHROPIC_EXPECTED_WORKSPACE_ID', None))}"


def tagged_worker_id(tag: str) -> str:
    return f"{socket.gethostname()[:40]}-{uuid.uuid4().hex[:8]}-{tag}"


def main() -> int:  # pragma: no cover - long-running process
    from core.config import settings
    from db.database import SessionLocal, engine
    from llm_gateway.gateway import build_gateway

    logging.basicConfig(level=logging.INFO)
    if settings.DB_ROLE_ENFORCEMENT == "enforce":
        from core.db_role_check import enforce_restricted_role

        enforce_restricted_role(engine)  # same restricted-role guarantee as the API
    worker = Worker(SessionLocal, build_gateway(), worker_id=tagged_worker_id(endpoint_tag(settings)),
                    lease_seconds=settings.WORKER_LEASE_SECONDS)
    process = WorkerProcess(worker, settings.WORKER_POLL_SECONDS)
    process.install_signal_handlers()
    logger.info("agent worker %s started", worker.worker_id)
    return process.run()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
