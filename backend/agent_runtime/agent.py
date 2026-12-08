"""The agent contract."""
from __future__ import annotations

import abc
from typing import ClassVar, Type

from agent_runtime.schemas import AgentInput, AgentOutput


class Agent(abc.ABC):
    name: ClassVar[str]
    version: ClassVar[str]
    input_model: ClassVar[Type[AgentInput]]
    output_model: ClassVar[Type[AgentOutput]]
    # Tools this agent may call through AgentContext.tool(); anything else is refused.
    allowed_tools: ClassVar[frozenset[str]] = frozenset()
    max_attempts: ClassVar[int] = 3
    # Bounded loop: at most this many tool calls per attempt; the next one ends the job (STEP_LIMIT, not retried).
    max_tool_calls: ClassVar[int] = 500
    # A job must belong to a decision (deal) for decision-scoped agents.
    requires_decision: ClassVar[bool] = True
    # False for system agents that only the platform enqueues (e.g. document ingestion).
    user_enqueueable: ClassVar[bool] = True

    def on_job_terminated(self, db, job, status: str) -> None:
        """Hook: the job ended 'failed' or 'cancelled' (including without running,
        e.g. attempts exhausted after lease expiries). Runs inside the worker's
        finalising transaction; must not commit. Default: nothing."""

    @abc.abstractmethod
    def run(self, ctx, inp: AgentInput) -> AgentOutput:
        """Do the work. Use ctx.llm() for model calls, ctx.tool() for data access,
        ctx.check_cancelled() between steps. Never access providers directly."""


class AgentRegistry:
    def __init__(self, agents=()):
        self._agents: dict[str, Agent] = {}
        for a in agents:
            self.register(a)

    def register(self, agent: Agent) -> Agent:
        for attr in ("name", "version", "input_model", "output_model"):
            if not hasattr(agent, attr):
                raise TypeError(f"agent {agent!r} must define {attr}")
        if not issubclass(agent.output_model, AgentOutput) or not issubclass(agent.input_model, AgentInput):
            raise TypeError("agent schemas must subclass AgentInput / AgentOutput")
        if agent.name in self._agents:
            raise ValueError(f"agent {agent.name} already registered")
        self._agents[agent.name] = agent
        return agent

    def get(self, name: str) -> Agent:
        from agent_runtime.errors import UnknownAgent

        if name not in self._agents:
            raise UnknownAgent(f"unknown agent {name!r}")
        return self._agents[name]

    def names(self) -> list[str]:
        return sorted(self._agents)


def run_termination_hook(registry: AgentRegistry, db, job, status: str) -> None:
    """Call the job's agent hook for a failed/cancelled job inside a savepoint; a hook
    failure is logged (type only) and never blocks the job's own state change."""
    import logging

    from agent_runtime.errors import UnknownAgent

    try:
        agent = registry.get(job.agent_name)
    except UnknownAgent:
        return
    try:
        with db.begin_nested():
            agent.on_job_terminated(db, job, status)
    except Exception as exc:  # noqa: BLE001
        logging.getLogger("apex.agent_runtime").warning(
            "job %s: termination hook failed type=%s", job.public_id, type(exc).__name__)


def default_registry() -> AgentRegistry:
    from agent_runtime.agents.diligence import SPECIALISTS, DiligenceWorkflowAgent
    from agent_runtime.agents.document_ingestion import DocumentIngestionAgent
    from agent_runtime.agents.evidence_extraction import EvidenceExtractionAgent
    from agent_runtime.agents.ic_report import ICReportGenerationAgent
    from agent_runtime.agents.specialists import SPECIALIST_AGENTS

    return AgentRegistry([EvidenceExtractionAgent(), DocumentIngestionAgent(), DiligenceWorkflowAgent(),
                          ICReportGenerationAgent(),
                          *(cls() for cls in SPECIALISTS), *(cls() for cls in SPECIALIST_AGENTS)])
