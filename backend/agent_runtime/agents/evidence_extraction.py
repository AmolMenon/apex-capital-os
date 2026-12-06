"""Evidence extraction agent: claims from a deal document, each cited to its chunk.

Uses the existing extraction prompt (services/extraction_service.py) through the
LLM gateway. Every quoted span is checked deterministically against the source
chunk; `verified` reflects that check, not the model. Results are returned as the
job output (no writes to the claims table).
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

from agent_runtime.agent import Agent
from agent_runtime.schemas import AgentInput, AgentOutput, Citation
from llm_gateway.types import LLMRequest
from services.extraction_service import EXTRACTION_SYSTEM_PROMPT
from services.ingestion_service import IngestionService

Provenance = Literal["Hard Evidence", "Soft Evidence", "Marketing Claim", "Forward Looking Statement",
                     "Assumption", "Unknown"]


class _ModelItem(BaseModel):
    statement: str = Field(min_length=1, max_length=2000)
    category: str = Field(max_length=100)
    provenance_type: Provenance
    quoted_evidence_span: str = Field(default="", max_length=2000)
    confidence_score: int = Field(ge=0, le=100)
    extraction_rationale: Optional[str] = Field(default=None, max_length=2000)


class _ModelOutput(BaseModel):
    """What the model must return for one chunk."""
    items: list[_ModelItem]


class EvidenceExtractionInput(AgentInput):
    document_id: int = Field(gt=0)
    max_chunks: int = Field(default=200, ge=1, le=2000)


class ExtractedClaim(BaseModel):
    statement: str
    category: str
    provenance_type: Provenance
    model_confidence: int
    citation: Citation


class EvidenceExtractionOutput(AgentOutput):
    document_id: int
    chunks_processed: int
    claims: list[ExtractedClaim] = Field(default_factory=list)
    unverified_claims: int = 0


class EvidenceExtractionAgent(Agent):
    name = "evidence_extraction"
    version = "1.0.0"
    input_model = EvidenceExtractionInput
    output_model = EvidenceExtractionOutput
    allowed_tools = frozenset({"document_chunks"})

    def run(self, ctx, inp: EvidenceExtractionInput) -> EvidenceExtractionOutput:
        chunks = ctx.tool("document_chunks", document_id=inp.document_id)[: inp.max_chunks]
        claims: list[ExtractedClaim] = []
        for chunk in chunks:
            ctx.check_cancelled()
            result = ctx.llm(LLMRequest(system=EXTRACTION_SYSTEM_PROMPT,
                                        prompt=f"Text to analyze:\n\n{chunk['content']}",
                                        output_model=_ModelOutput, purpose="extraction"))
            source = IngestionService.normalize_text(chunk["canonical_content"] or chunk["content"] or "")
            for item in result.output.items:
                span = item.quoted_evidence_span.strip()
                verified = bool(span) and IngestionService.normalize_text(span) in source
                claims.append(ExtractedClaim(
                    statement=item.statement, category=item.category, provenance_type=item.provenance_type,
                    model_confidence=item.confidence_score,
                    citation=Citation(source_type="chunk", source_id=str(chunk["chunk_id"]), quote=span or None,
                                      page=chunk["page"], verified=verified)))
        ctx.log("extraction_summary", chunks=len(chunks), claims=len(claims),
                unverified=sum(not c.citation.verified for c in claims))
        return EvidenceExtractionOutput(
            document_id=inp.document_id, chunks_processed=len(chunks), claims=claims,
            unverified_claims=sum(not c.citation.verified for c in claims),
            citations=[c.citation for c in claims if c.citation.verified])
