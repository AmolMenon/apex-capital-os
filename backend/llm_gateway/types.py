from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Type

from pydantic import BaseModel


@dataclass
class LLMRequest:
    """One logical model call. `output_model` (a Pydantic model) or `json_schema`
    requests structured JSON; neither means free text."""
    system: str
    prompt: str
    purpose: str = "default"
    output_model: Optional[Type[BaseModel]] = None
    json_schema: Optional[dict] = None
    model: Optional[str] = None          # explicit override of the routed model
    max_tokens: Optional[int] = None
    temperature: float = 0.0
    # Accounting / ledger context (no content): tenant, job and caller identifiers.
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def add(self, other: "Usage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens


@dataclass
class LLMResult:
    provider: str
    model: str
    purpose: str
    data: Any                       # dict for structured calls, str for text calls
    output: Optional[BaseModel]     # validated instance when output_model was given
    usage: Usage
    cost_usd: Optional[float]       # None when no price is configured for the model
    latency_ms: int
    attempts: int
    repaired: bool = False


@dataclass
class LLMCallRecord:
    """One provider HTTP call, for the cost/usage ledger. Never contains content."""
    provider: str
    model: str
    purpose: str
    attempt: int
    status: str                     # "succeeded" | error code
    usage: Usage
    cost_usd: Optional[float]
    latency_ms: int
    metadata: dict[str, Any]
