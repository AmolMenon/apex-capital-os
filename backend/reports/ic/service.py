"""IC report service: generate (versioned), regenerate one section, edit a section, read, export.

Reports and sections are append-only (a regenerated or edited section is a new section version; a new
generation is a new report version), so every earlier version stays readable and exportable.
"""
from __future__ import annotations

import logging
import uuid
from typing import Optional

from sqlalchemy import func

from agent_runtime.common import utcnow
from db.models import ICReport, ICReportSection
from reports import export as EX
from reports.ic import compose as C
from reports.ic import pack as P
from reports.ic.sections import BY_KEY, RULES_ONLY, ORDER, layout

logger = logging.getLogger("apex.ic_report")


class ReportError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _uid() -> str:
    return str(uuid.uuid4())


def llm_available() -> bool:
    """True when model-written sections could be generated: live mode and a key for the synthesis route."""
    from core.config import settings

    if settings.APEX_LLM_MODE != "live":
        return False
    from llm_gateway import config as cfg

    route = cfg.resolve_route(C.LLM_PURPOSE, settings)
    return bool(cfg.api_key(route.provider, settings))


def gateway_or_none(workspace_id: int, session_factory=None):
    """The live LLM gateway bound to the report's workspace, so every section call is reserved against its budget
    and written to the llm_calls ledger; None when no model can be called (the caller reports it)."""
    if not llm_available():
        return None
    from core.config import settings
    from llm_gateway.gateway import bind_to_workspace, build_gateway

    if session_factory is None:
        from db.database import SessionLocal as session_factory
    return bind_to_workspace(build_gateway(settings), session_factory, workspace_id)


def create(db, workspace_id: int, decision_id: int, user_id: Optional[int], generator: str) -> ICReport:
    if generator not in ("llm", "evidence_only"):
        raise ReportError("INVALID_GENERATOR", "generator must be llm or evidence_only")
    pack = P.build(db, workspace_id, decision_id)
    rec = C.recommendation(pack)
    last = db.query(func.max(ICReport.version_no)).filter_by(decision_id=decision_id).scalar() or 0
    if last:
        # A version under IC review stays the one the review screen shows until the review moves on: a new version
        # would hide it. The reviewer requests changes, rejects, or records the decision first.
        from reports.ic import review as RV

        prev = db.query(ICReport).filter_by(decision_id=decision_id, version_no=last).one()
        under_review = RV.state(RV.trail(db, prev))
        if under_review in ("submitted", "approved"):
            raise ReportError("REVIEW_IN_PROGRESS",
                              f"Report v{last} is {under_review} for IC review. A new version can be generated after "
                              "a reviewer requests changes, rejects it, or records the decision.")
    now = utcnow()
    r = ICReport(public_id=_uid(), workspace_id=workspace_id, decision_id=decision_id, version_no=last + 1,
                 generator=generator, status="generating", recommendation=rec["category"], recommendation_basis=rec,
                 pack=pack, pack_sha256=pack["sha256"], created_by=user_id, created_at=now, updated_at=now)
    db.add(r)
    db.commit()
    return r


def _write(db, r: ICReport, key: str, result: Optional[dict], *, generator: str, user_id, error: Optional[str] = None,
           status: Optional[str] = None) -> ICReportSection:
    last = db.query(func.max(ICReportSection.version_no)).filter_by(report_id=r.id, section_key=key).scalar() or 0
    s = ICReportSection(public_id=_uid(), workspace_id=r.workspace_id, report_id=r.id, section_key=key,
                        version_no=last + 1, status=status or ("failed" if error else "generated"), generator=generator,
                        content={"blocks": result["blocks"]} if result else {"blocks": []},
                        markdown=result["markdown"] if result else "", validation=result["validation"] if result else
                        {"generator": generator, "error": error}, error=error,
                        model=(result or {}).get("validation", {}).get("model"), created_by=user_id, created_at=utcnow())
    db.add(s)
    db.commit()
    return s


def generate_section(db, r: ICReport, key: str, gateway=None, user_id=None) -> ICReportSection:
    rec = r.recommendation_basis
    if key in C.BUILT_SECTIONS:
        return _write(db, r, key, C.BUILT_SECTIONS[key](r.pack), generator="evidence_only", user_id=user_id)
    if key not in BY_KEY:
        raise ReportError("LEGACY_SECTION", f"section {key} belongs to the earlier 16-section layout and is not "
                                            "regenerated; generate a new report version")
    if r.generator == "evidence_only" or key in RULES_ONLY:
        return _write(db, r, key, C.evidence_only(key, r.pack, rec), generator="evidence_only", user_id=user_id)
    if gateway is None:
        return _write(db, r, key, None, generator="llm", user_id=user_id,
                      error="LLM unavailable: APEX_LLM_MODE is not 'live' or no provider key is configured. "
                            "Generate an evidence-only report, or configure the LLM and regenerate this section.")
    try:
        return _write(db, r, key, C.llm(key, r.pack, rec, gateway), generator="llm", user_id=user_id)
    except Exception as e:  # noqa: BLE001 - recorded on the section, never replaced by placeholder content
        logger.warning("IC section %s failed: %s", key, type(e).__name__)
        return _write(db, r, key, None, generator="llm", user_id=user_id, error=f"{type(e).__name__}: {e}"[:1000])


def run_all(db, r: ICReport, gateway=None, user_id=None) -> ICReport:
    for key in ORDER:
        generate_section(db, r, key, gateway, user_id)
    current = current_sections(db, r)
    failed = [k for k, s in current.items() if s.status == "failed"]
    drafted = [k for k in current if k not in C.BUILT_SECTIONS and k not in RULES_ONLY]
    r.status = "complete" if not failed else ("failed" if len(failed) == len(drafted) else "incomplete")
    r.validation = summary(current)
    r.updated_at = utcnow()
    db.commit()
    return r


def keys(db, r: ICReport) -> list[str]:
    """The report's section keys in order: the layout it was generated with."""
    present = [k for (k,) in db.query(ICReportSection.section_key).filter_by(report_id=r.id).distinct()]
    return [k for k, _ in layout(present)]


def titles(db, r: ICReport) -> dict[str, str]:
    present = [k for (k,) in db.query(ICReportSection.section_key).filter_by(report_id=r.id).distinct()]
    return dict(layout(present))


def current_sections(db, r: ICReport) -> dict[str, ICReportSection]:
    out: dict[str, ICReportSection] = {}
    for s in db.query(ICReportSection).filter_by(report_id=r.id).order_by(ICReportSection.version_no):
        out[s.section_key] = s
    return out


def summary(current: dict[str, ICReportSection]) -> dict:
    return {"sections": len(current), "failed": [k for k, s in current.items() if s.status == "failed"],
            "edited": [k for k, s in current.items() if s.status == "edited"],
            "citations": sum((s.validation or {}).get("citations", 0) for s in current.values()),
            "removed_blocks": sum((s.validation or {}).get("removed_blocks", 0) for s in current.values()),
            "missing_subsections": {k: (s.validation or {}).get("missing_subsections", []) for k, s in current.items()
                                    if (s.validation or {}).get("missing_subsections")}}


def edit_section(db, r: ICReport, key: str, markdown: str, user_id: int) -> ICReportSection:
    if key not in keys(db, r):
        raise ReportError("UNKNOWN_SECTION", f"unknown section {key}")
    ids = {i["id"] for i in r.pack["items"]}
    import re

    cited = set(re.findall(r"\[([EFCQ]\d+)\]", markdown))
    unknown = sorted(cited - ids)
    result = {"blocks": [{"type": "analyst_edit", "text": markdown}], "markdown": markdown.strip() + "\n",
              "validation": {"generator": "analyst_edit", "citations": len(cited), "unknown_citations": unknown,
                             "removed_blocks": 0, "issues": [{"issue": "unknown_citation", "citations": unknown}] if unknown
                             else [], "missing_subsections": []}}
    s = _write(db, r, key, result, generator="analyst_edit", user_id=user_id, status="edited")
    r.validation, r.updated_at = summary(current_sections(db, r)), utcnow()
    db.commit()
    return s


def markdown(db, r: ICReport) -> str:
    cur = current_sections(db, r)
    secs = {k: {"status": s.status, "markdown": s.markdown, "generator": s.generator, "error": s.error} for k, s in cur.items()}
    return C.assemble(r.pack, r.recommendation_basis, secs,
                      {"version": r.version_no, "generated_at": r.created_at.isoformat() + "Z", "generator": r.generator})


def export(db, r: ICReport, fmt: str) -> tuple[bytes, str, str]:
    md = markdown(db, r)
    title = f"IC Report {r.pack['deal'].get('company') or r.pack['deal'].get('title')} v{r.version_no}"
    name = f"ic-report-deal{r.decision_id}-v{r.version_no}"
    if fmt == "markdown":
        return md.encode(), "text/markdown; charset=utf-8", f"{name}.md"
    if fmt == "docx":
        return EX.to_docx(md, title), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", f"{name}.docx"
    if fmt == "pdf":
        return EX.to_pdf(md, title), "application/pdf", f"{name}.pdf"
    raise ReportError("INVALID_FORMAT", "format must be markdown, docx or pdf")
