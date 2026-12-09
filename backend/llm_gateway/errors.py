"""Typed, sanitised LLM errors.

They subclass the existing services.llm_provider exceptions so the API's
handlers keep mapping them to fixed 503 / 502 bodies (no provider detail leaks).
Messages never contain prompts, outputs, URLs with credentials or API keys.
"""
from __future__ import annotations

from services.llm_provider import LLMNotConfiguredError, LLMProviderException


class LLMGatewayError(LLMProviderException):
    code = "LLM_PROVIDER_ERROR"
    retryable = False

    def __init__(self, message: str = "", *, provider: str | None = None, retry_after: float | None = None,
                 billing_unknown: bool = False):
        super().__init__(message or self.code)
        self.provider = provider
        self.retry_after = retry_after
        # True when the provider may have processed (and billed) the request although no usable answer came back:
        # a timeout, a dropped connection, a 200 whose body could not be read, an HTTP 408 or any 5xx. The budget then
        # keeps the call's full reservation as a possible charge instead of releasing it. A 4xx rejection (400, 401,
        # 403, 404, 409, 413, 429) is refused before processing and is not billed.
        self.billing_unknown = billing_unknown


class LLMNotConfigured(LLMNotConfiguredError, LLMGatewayError):
    code = "LLM_NOT_CONFIGURED"


class LLMAuthError(LLMGatewayError):
    code = "LLM_AUTH_FAILED"


class LLMQuotaExceeded(LLMGatewayError):
    code = "LLM_QUOTA_EXCEEDED"


class LLMInvalidRequest(LLMGatewayError):
    code = "LLM_INVALID_REQUEST"


class LLMRateLimited(LLMGatewayError):
    code = "LLM_RATE_LIMITED"
    retryable = True


class LLMTimeout(LLMGatewayError):
    code = "LLM_TIMEOUT"
    retryable = True


class LLMUnavailable(LLMGatewayError):
    code = "LLM_UNAVAILABLE"
    retryable = True


class LLMInvalidOutput(LLMGatewayError):
    code = "LLM_INVALID_OUTPUT"


class LLMRefused(LLMGatewayError):
    """The model declined the request (stop_reason refusal). Billed; not retried."""
    code = "LLM_REFUSED"


class LLMOutputTruncated(LLMGatewayError):
    """The answer hit the output-token cap (stop_reason max_tokens) and is incomplete. Billed; not retried or
    repaired, because the same cap would cut the next answer too."""
    code = "LLM_OUTPUT_TRUNCATED"


class LLMProviderSpendLimit(LLMGatewayError):
    """The provider refused the request because a spend limit set on its side (organisation or workspace) is
    reached. Refused before processing: not billed. Fatal for an evaluation run: nothing more can be sent."""
    code = "LLM_PROVIDER_SPEND_LIMIT_REACHED"


class LLMProviderWorkspaceMismatch(LLMGatewayError):
    """The provider billed a call to a workspace other than the one this process is pinned to (or did not say which).
    The process sends nothing more; the call itself may have been billed."""
    code = "LLM_PROVIDER_WORKSPACE_MISMATCH"


class LLMBudgetExceeded(LLMGatewayError):
    code = "LLM_BUDGET_EXCEEDED"
