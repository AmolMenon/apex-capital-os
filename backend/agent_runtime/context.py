"""What an agent sees while running: tenant identity, the LLM gateway (with
ledger + usage accounting), the tool boundary, cancellation and event logging."""
from __future__ import annotations

from datetime import timedelta

from agent_runtime.common import record_event
import time

from agent_runtime.errors import JobCancelled, LeaseLost, StepLimitExceeded, ToolNotAllowed
from agent_runtime.tools import TOOLS
from db.models import AgentJob, LLMCall
from llm_gateway.types import LLMCallRecord, LLMRequest, LLMResult, Usage


class AgentContext:
    def __init__(self, *, db, job: AgentJob, agent, gateway, worker_id: str, clock, lease_seconds: int,
                 tools=None, budget=None):
        self.db = db
        self._job = job
        self._agent = agent
        self._gateway = gateway
        self._worker = worker_id
        self._clock = clock
        self._lease_seconds = lease_seconds
        self._tools = TOOLS if tools is None else tools
        self._budget = budget
        self.usage = Usage()
        self.cost_usd = None
        self.job_id = job.public_id
        self.workspace_id = job.workspace_id
        self.decision_id = job.decision_id
        self.user_id = job.created_by
        self.attempt = job.attempts
        self.max_attempts = job.max_attempts
        self.tool_calls = 0
        self.max_tool_calls = getattr(agent, "max_tool_calls", 500)

    # ------------------------------------------------------------------ LLM
    def llm(self, request: LLMRequest) -> LLMResult:
        request.metadata = {**request.metadata, "workspace_id": self.workspace_id, "job_id": self._job.id,
                            "agent": self._agent.name}
        result = self._gateway.generate(request, recorder=self._ledger, budget=self._budget)
        self.usage.add(result.usage)
        if result.cost_usd is not None:
            self.cost_usd = (self.cost_usd or 0.0) + result.cost_usd
        return result

    def _ledger(self, rec: LLMCallRecord) -> None:
        self.db.add(LLMCall(workspace_id=self.workspace_id, job_id=self._job.id, provider=rec.provider,
                            model=rec.model, purpose=rec.purpose, attempt=rec.attempt, status=rec.status,
                            input_tokens=rec.usage.input_tokens, output_tokens=rec.usage.output_tokens,
                            cost_usd=rec.cost_usd, latency_ms=rec.latency_ms, created_at=self._clock()))
        self.db.commit()

    # ------------------------------------------------------------------ tools
    def tool(self, name: str, **kwargs):
        if name not in self._agent.allowed_tools or name not in self._tools:
            record_event(self.db, self._job, "tool_refused", f"worker:{self._worker}", self._clock(), tool=name)
            self.db.commit()
            raise ToolNotAllowed(f"agent {self._agent.name} may not call tool {name!r}")
        if self.tool_calls >= self.max_tool_calls:
            record_event(self.db, self._job, "step_limit_reached", f"worker:{self._worker}", self._clock(),
                         tool=name, tool_calls=self.tool_calls, limit=self.max_tool_calls)
            self.db.commit()
            raise StepLimitExceeded(f"agent {self._agent.name} reached its limit of {self.max_tool_calls} tool calls")
        self.tool_calls += 1
        t0 = time.monotonic()
        ok = False
        try:
            out = self._tools[name](self, **kwargs)
            ok = True
            return out
        finally:
            # names and argument keys only: values can be document text or quotes
            record_event(self.db, self._job, "tool_called", f"worker:{self._worker}", self._clock(), tool=name,
                         n=self.tool_calls, ok=ok, ms=round((time.monotonic() - t0) * 1000),
                         args=sorted(kwargs))

    # ------------------------------------------------------------------ lifecycle
    def check_cancelled(self) -> None:
        """Cooperative cancellation point; also renews this worker's lease."""
        now = self._clock()
        row = self.db.query(AgentJob).filter(AgentJob.id == self._job.id).with_for_update().one()
        if row.lease_owner != self._worker or row.status != "running":
            self.db.rollback()
            raise LeaseLost("this worker no longer holds the job")
        if row.cancel_requested_at is not None:
            self.db.rollback()
            raise JobCancelled("cancellation requested")
        row.lease_expires_at = now + timedelta(seconds=self._lease_seconds)
        row.updated_at = now
        self.db.commit()

    def log(self, event_type: str, **detail) -> None:
        record_event(self.db, self._job, event_type, f"worker:{self._worker}", self._clock(), **detail)
        self.db.commit()
