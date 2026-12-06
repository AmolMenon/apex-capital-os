"""Provider-agnostic LLM gateway (Phase 2).

Single path for every model call: provider selection from central configuration
(Claude by default; OpenAI and Gemini pluggable), timeouts, retries with backoff,
structured-output validation with one repair round, typed errors, and token/cost
accounting through an optional ledger recorder. Agents and services never talk to
a provider directly.
"""
from llm_gateway.errors import (  # noqa: F401
    LLMAuthError, LLMBudgetExceeded, LLMGatewayError, LLMInvalidOutput, LLMInvalidRequest,
    LLMNotConfigured, LLMQuotaExceeded, LLMRateLimited, LLMTimeout, LLMUnavailable,
)
from llm_gateway.gateway import LLMGateway, build_gateway  # noqa: F401
from llm_gateway.types import LLMCallRecord, LLMRequest, LLMResult, Usage  # noqa: F401
