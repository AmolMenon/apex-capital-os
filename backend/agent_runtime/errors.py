class AgentRuntimeError(Exception):
    code = "AGENT_ERROR"
    retryable = False


class JobNotFound(AgentRuntimeError):
    code = "JOB_NOT_FOUND"


class IdempotencyConflict(AgentRuntimeError):
    code = "IDEMPOTENCY_CONFLICT"


class UnknownAgent(AgentRuntimeError):
    code = "UNKNOWN_AGENT"


class InvalidAgentInput(AgentRuntimeError):
    code = "INVALID_INPUT"


class InvalidAgentOutput(AgentRuntimeError):
    code = "INVALID_OUTPUT"


class ToolNotAllowed(AgentRuntimeError):
    code = "TOOL_NOT_ALLOWED"


class ToolError(AgentRuntimeError):
    code = "TOOL_ERROR"


class JobCancelled(AgentRuntimeError):
    code = "CANCELLED"


class LeaseLost(AgentRuntimeError):
    code = "LEASE_LOST"


class RetryableAgentError(AgentRuntimeError):
    """Raise from an agent for a transient failure that should be retried."""
    code = "AGENT_TRANSIENT"
    retryable = True


class StepLimitExceeded(AgentRuntimeError):
    """The job reached its agent's cap on tool calls (a bounded loop). Not retried: the run ends cleanly and every
    checkpoint written before the cap is kept."""
    code = "STEP_LIMIT"
