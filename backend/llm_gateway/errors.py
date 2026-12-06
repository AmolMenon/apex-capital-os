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

    def __init__(self, message: str = "", *, provider: str | None = None, retry_after: float | None = None):
        super().__init__(message or self.code)
        self.provider = provider
        self.retry_after = retry_after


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


class LLMBudgetExceeded(LLMGatewayError):
    code = "LLM_BUDGET_EXCEEDED"
