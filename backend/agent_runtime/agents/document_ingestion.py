"""Document ingestion agent (Phase 3B): parses a stored original into anchored,
hashed, embedded segments. Deterministic (no LLM). Runs on the durable job queue,
so it inherits leases, crash recovery, retries with backoff and cancellation.

* Transient object-storage faults are retried (version returns to 'queued').
* Parser/format outcomes are final (version 'failed' / 'rejected'); the job
  itself succeeds and reports the version's final state.
* If the job ends without finishing the version (attempts exhausted after
  repeated crashes, cancellation, unexpected error), `on_job_terminated` marks
  the version failed so it never stays pending forever.
"""
from __future__ import annotations

import json
import logging
from typing import Optional

from pydantic import Field

from agent_runtime.agent import Agent
from agent_runtime.schemas import AgentInput, AgentOutput
from core.config import settings

logger = logging.getLogger("apex.docintel")


class DocumentIngestionInput(AgentInput):
    version_id: str = Field(pattern=r"^[0-9a-f\-]{36}$")


class DocumentIngestionOutput(AgentOutput):
    version_id: str
    status: str
    error_code: Optional[str] = None
    segment_count: Optional[int] = None


class DocumentIngestionAgent(Agent):
    name = "document_ingestion"
    version = "1.0.0"
    input_model = DocumentIngestionInput
    output_model = DocumentIngestionOutput
    allowed_tools = frozenset({"ingest_document_version"})
    max_attempts = settings.INGEST_MAX_ATTEMPTS
    user_enqueueable = False  # created only by uploads / reprocess requests

    def run(self, ctx, inp: DocumentIngestionInput) -> DocumentIngestionOutput:
        ctx.check_cancelled()
        r = ctx.tool("ingest_document_version", version_id=inp.version_id)
        ctx.log("ingestion_summary", status=r["status"], error_code=r["error_code"], segments=r["segment_count"])
        return DocumentIngestionOutput(**r)

    def on_job_terminated(self, db, job, status: str) -> None:
        from docintel.service import DocumentService

        try:
            version_id = json.loads(job.input_json)["version_id"]
        except (ValueError, KeyError, TypeError):
            return
        code = "INGESTION_CANCELLED" if status == "cancelled" else "INGESTION_FAILED"
        DocumentService(db).abandon(job.workspace_id, version_id, code)
