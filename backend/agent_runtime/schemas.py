"""Standard agent I/O building blocks: every output carries citations."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class Citation(BaseModel):
    """Where a statement comes from. `verified` is set by deterministic code (span
    checks), never by the model."""
    model_config = ConfigDict(extra="forbid")
    source_type: Literal["chunk", "claim", "document", "external"]
    source_id: str
    quote: Optional[str] = Field(default=None, max_length=2000)
    page: Optional[int] = None
    verified: bool = False


class AgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AgentOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    citations: list[Citation] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
