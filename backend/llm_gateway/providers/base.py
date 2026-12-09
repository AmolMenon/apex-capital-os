"""Provider adapter contract and shared HTTP/error mapping.

Adapters only translate a ProviderCall into one HTTP request and the response
back. Retries, validation, routing and accounting live in the gateway.
"""
from __future__ import annotations

import abc
import re
from dataclasses import dataclass
from typing import Any, Optional

import requests

from llm_gateway.errors import (
    LLMAuthError, LLMGatewayError, LLMInvalidRequest, LLMProviderSpendLimit, LLMQuotaExceeded, LLMRateLimited,
    LLMTimeout, LLMUnavailable,
)


@dataclass
class ProviderCall:
    system: str
    prompt: str
    model: str
    max_tokens: int
    temperature: float
    timeout_s: float
    json_schema: Optional[dict] = None   # request structured JSON matching this schema


@dataclass
class ProviderResponse:
    text: Optional[str]                  # raw text (JSON text for structured calls)
    data: Optional[dict]                 # native structured output, when the API returns one
    input_tokens: int
    output_tokens: int
    stop_reason: Optional[str] = None    # provider's reason for stopping (e.g. end_turn, max_tokens, refusal)


class Provider(abc.ABC):
    name: str = ""

    def __init__(self, api_key: Optional[str], http: Any = None):
        self._api_key = api_key
        self._http = http or requests.Session()

    def configured(self) -> bool:
        return bool(self._api_key)

    @abc.abstractmethod
    def call(self, c: ProviderCall) -> ProviderResponse: ...

    # ------------------------------------------------------------------ shared
    def _post(self, url: str, headers: dict, body: dict, timeout_s: float, *, with_headers: bool = False):
        """The parsed JSON body; with_headers=True returns (body, response headers with lower-case names)."""
        try:
            resp = self._http.post(url, headers=headers, json=body, timeout=timeout_s)
        except requests.Timeout:
            # the request may have reached the model: it can still be billed
            raise LLMTimeout(f"{self.name} request timed out", provider=self.name, billing_unknown=True) from None
        except requests.RequestException:
            raise LLMUnavailable(f"{self.name} connection failed", provider=self.name, billing_unknown=True) from None
        if resp.status_code >= 400:
            raise self._map_error(resp)
        try:
            data = resp.json()
        except ValueError:
            raise LLMUnavailable(f"{self.name} returned a non-JSON response", provider=self.name,
                                 billing_unknown=True) from None
        if with_headers:
            return data, {str(k).lower(): v for k, v in (getattr(resp, "headers", None) or {}).items()}
        return data

    def _map_error(self, resp) -> LLMGatewayError:
        status = resp.status_code
        try:
            body = resp.json()
        except ValueError:
            body = {}
        text = str(body).lower()
        retry_after = _retry_after(resp, body)
        msg = f"{self.name} HTTP {status}"
        if self._is_spend_limit(status, text):
            return LLMProviderSpendLimit(msg, provider=self.name)
        if status in (401, 403):
            return LLMAuthError(msg, provider=self.name)
        if status == 429:
            if self._is_quota(text):
                return LLMQuotaExceeded(msg, provider=self.name)
            return LLMRateLimited(msg, provider=self.name, retry_after=retry_after)
        if status in (408, 409) or status >= 500:
            # a server-side failure (5xx) or a request timeout (408) may come after the model processed the request,
            # and the published pricing does not say such requests are free: keep the reservation as a possible
            # charge. 409 is a conflict raised before processing.
            return LLMUnavailable(msg, provider=self.name, retry_after=retry_after,
                                  billing_unknown=status != 409)
        return LLMInvalidRequest(msg, provider=self.name)

    def _is_quota(self, body_text: str) -> bool:
        return False

    def _is_spend_limit(self, status: int, body_text: str) -> bool:
        return False


def _retry_after(resp, body) -> Optional[float]:
    header = (getattr(resp, "headers", None) or {}).get("retry-after") or \
        (getattr(resp, "headers", None) or {}).get("Retry-After")
    if header:
        try:
            return float(header)
        except ValueError:
            pass
    # Google RPC RetryInfo (ported from services/llm_provider.py)
    details = ((body.get("error") or {}).get("details") if isinstance(body, dict) else None) or []
    for detail in details if isinstance(details, list) else []:      # Gemini: a list; Anthropic: an object
        if not isinstance(detail, dict):
            continue
        if detail.get("@type", "").endswith("google.rpc.RetryInfo"):
            m = re.match(r"^([\d.]+)s$", str(detail.get("retryDelay", "")))
            if m:
                return float(m.group(1))
    return None
