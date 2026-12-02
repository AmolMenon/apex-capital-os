"""Tool boundary: agents reach data only through registered, tenant-scoped tools."""
from __future__ import annotations

from typing import Callable

from agent_runtime.errors import ToolError
from db.models import Chunk, Decision, Document


def document_chunks(ctx, document_id: int) -> list[dict]:
    """Chunks of one document of the job's own decision, in the job's own workspace."""
    if ctx.decision_id is None:
        raise ToolError("document_chunks requires a decision-scoped job")
    doc = (ctx.db.query(Document).join(Decision, Decision.id == Document.decision_id)
           .filter(Document.id == document_id, Document.decision_id == ctx.decision_id,
                   Decision.workspace_id == ctx.workspace_id).first())
    if doc is None:
        raise ToolError("document not found for this job")  # same answer for "absent" and "other tenant"
    rows = ctx.db.query(Chunk).filter(Chunk.document_id == doc.id).order_by(Chunk.chunk_index).all()
    return [{"chunk_id": c.id, "page": c.page_number, "content": c.content,
             "canonical_content": c.canonical_content} for c in rows]


TOOLS: dict[str, Callable] = {"document_chunks": document_chunks}
