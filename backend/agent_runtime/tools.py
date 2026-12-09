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


def _scope(ctx):
    if ctx.decision_id is None:
        raise ToolError("document tools require a decision-scoped job")
    return {"workspace_id": ctx.workspace_id, "decision_id": ctx.decision_id}


def search_documents(ctx, query: str, k: int = 8, mode: str = "hybrid") -> list[dict]:
    """Hybrid retrieval over the job's own decision documents. Each item carries the
    stored segment text and its verifiable source anchor (docintel.retrieval.Evidence)."""
    from docintel.retrieval import search

    try:
        return [e.to_dict() for e in search(ctx.db, query=query, k=k, mode=mode, **_scope(ctx))]
    except ValueError as exc:
        raise ToolError(str(exc)) from None


def scan_documents(ctx, terms: list, limit: int = 20) -> dict:
    """Exhaustive term scan over the job's own decision documents (company and analyst
    documents; the Apex consumer evidence pack is excluded)."""
    from docintel.retrieval import scan_terms

    if not isinstance(terms, list) or not all(isinstance(t, str) and 0 < len(t) <= 100 for t in terms):
        raise ToolError("terms must be a list of 1-100 character strings")
    return scan_terms(ctx.db, terms=terms, limit=max(1, min(int(limit), 50)), **_scope(ctx))


def document_segments(ctx, document_id: str, limit: int = 8) -> list[int]:
    """Segment ids of one small document of the job's own decision (empty if larger than limit)."""
    from docintel.retrieval import document_segment_ids

    return document_segment_ids(ctx.db, document_id=str(document_id), limit=max(1, min(int(limit), 20)),
                                **_scope(ctx))


def get_segment(ctx, segment_id: int) -> dict:
    from docintel.retrieval import SegmentNotFound, get_segment as _get

    try:
        return _get(ctx.db, segment_id=int(segment_id), **_scope(ctx)).to_dict()
    except SegmentNotFound:
        raise ToolError("segment not found for this job") from None


def verify_quote(ctx, segment_id: int, quote: str) -> bool:
    from docintel.retrieval import SegmentNotFound, verify_quote as _verify

    try:
        return _verify(ctx.db, segment_id=int(segment_id), quote=quote, **_scope(ctx))
    except SegmentNotFound:
        raise ToolError("segment not found for this job") from None


def ingest_document_version(ctx, version_id: str) -> dict:
    """Process one stored document version of the job's own decision and workspace."""
    from docintel.service import DocumentNotFound, DocumentService

    scope = _scope(ctx)
    try:
        v = DocumentService(ctx.db).process_stored(scope["workspace_id"], scope["decision_id"], str(version_id),
                                                   attempt=ctx.attempt, max_attempts=ctx.max_attempts)
    except DocumentNotFound:
        raise ToolError("document version not found for this job") from None
    if v.status == "ready":
        from research.service import on_version_ready
        on_version_ready(ctx.db, v)     # claims of a research source collected before its document was ready
    return {"version_id": v.public_id, "status": v.status, "error_code": v.error_code,
            "segment_count": v.segment_count}


class _JobGateway:
    """The gateway interface IC report sections expect, routed through the agent context (budget + ledger)."""

    def __init__(self, ctx):
        self._ctx = ctx

    def generate(self, req):
        return self._ctx.llm(req)


def generate_ic_report(ctx, report_id: str, section_key=None) -> dict:
    """Write the sections of an IC report version of the job's own decision (all, or one regenerated section)."""
    from db.models import ICReport
    from reports.ic import service as S

    scope = _scope(ctx)
    r = ctx.db.query(ICReport).filter_by(public_id=str(report_id), **scope).first()
    if r is None:
        raise ToolError("IC report not found for this job")
    # model-written sections go through the job's own context: reserved against the workspace budget and written
    # to the ledger with this job's id, exactly like every other agent call
    gw = _JobGateway(ctx) if (r.generator == "llm" and S.llm_available()) else None
    if section_key is None:
        S.run_all(ctx.db, r, gw, ctx.user_id)
    else:
        if section_key not in S.keys(ctx.db, r):
            raise ToolError("unknown IC report section")
        try:
            S.generate_section(ctx.db, r, section_key, gw, ctx.user_id)
        except S.ReportError as e:
            raise ToolError(str(e)) from None
        r.validation = S.summary(S.current_sections(ctx.db, r))
        r.status = "complete" if not r.validation["failed"] else "incomplete"
        ctx.db.commit()
    v = r.validation or {}
    return {"report_id": r.public_id, "status": r.status, "sections_done": len(S.current_sections(ctx.db, r)),
            "sections_failed": len(v.get("failed") or [])}


def _run(ctx, run_id: str, lock: bool = False):
    from diligence import store

    try:
        return store.get_run(ctx.db, str(run_id), lock=lock, **_scope(ctx))
    except store.RunNotFound:
        raise ToolError("diligence run not found for this job") from None


def diligence_run(ctx, run_id: str) -> dict:
    """A diligence run of the job's own decision with its validated stage outputs."""
    from diligence import store

    from db.models import DiligenceConsumerSnapshot, DiligenceLedgerSnapshot

    run = _run(ctx, run_id)
    snap = ctx.db.query(DiligenceConsumerSnapshot).filter_by(run_id=run.id, workspace_id=run.workspace_id).first()
    ledger = ctx.db.query(DiligenceLedgerSnapshot).filter_by(run_id=run.id, workspace_id=run.workspace_id).first()
    return {"run_id": run.public_id, "playbook_id": run.playbook_id, "status": run.status,
            "stages": {r.stage: r.output for r in store.stage_rows(ctx.db, run)},
            "consumer": snap.snapshot if snap else None, "ledger": ledger.snapshot if ledger else None}


def diligence_save_stage(ctx, run_id: str, stage: str, seq: int, output: dict, model: str | None = None) -> None:
    from diligence import store
    from diligence.playbook import STAGE_ORDER

    if stage not in STAGE_ORDER:
        raise ToolError("unknown diligence stage")
    run = _run(ctx, run_id)
    row = store.save_stage(ctx.db, run, stage, int(seq), output, model, actor=f"job:{ctx.job_id}")
    # Report platform Phase 1: the evidence store is the system of record. Projection is
    # idempotent and runs in the same transaction as the stage record.
    from evidence.project import project_stage

    project_stage(ctx.db, run, stage, row.output)
    if stage == STAGE_ORDER[-1]:
        from evidence.coverage import assess

        assess(ctx.db, run.workspace_id, run.decision_id, run.playbook_id, run=run, actor=f"job:{ctx.job_id}")
    ctx.db.commit()


def diligence_update_run(ctx, run_id: str, **fields) -> None:
    from diligence import store

    run = _run(ctx, run_id, lock=True)
    try:
        store.update_run(ctx.db, run, actor=f"job:{ctx.job_id}", **fields)
    except (store.RunStateError, ValueError) as exc:
        ctx.db.rollback()
        raise ToolError(str(exc)) from None
    ctx.db.commit()


TOOLS: dict[str, Callable] = {"diligence_run": diligence_run, "diligence_save_stage": diligence_save_stage,
                              "diligence_update_run": diligence_update_run,
"document_chunks": document_chunks, "search_documents": search_documents,
                              "get_segment": get_segment, "verify_quote": verify_quote,
                              "scan_documents": scan_documents, "document_segments": document_segments,
                              "ingest_document_version": ingest_document_version,
                              "generate_ic_report": generate_ic_report}
