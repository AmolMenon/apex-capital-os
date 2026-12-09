"""v2 IC report API: generate (versioned), monitor, preview, regenerate or edit one section, inspect the
evidence behind any citation, export Markdown / DOCX / PDF.

Generation runs as a durable agent job (ic_report_generation; inline in APP_ENV=test). With generator=llm, a missing or failing
LLM marks the affected sections FAILED with the error (no placeholder content); generator=evidence_only
needs no model. Tenant-scoped; Viewer read-only, Founder no access.
"""
from __future__ import annotations

import logging
from typing import Literal, Optional

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from core.config import settings
from core.problems import Problem
from db.database import get_db
from db.models import ICReport, ICReportSection
from diligence import policy
from docintel.service import DocumentNotFound, decision_workspace, member_workspaces
from deals.service import DealError
from reports.ic import review as RV
from reports.ic import service as S
from reports.ic.sections import LEGACY_ONLY

router = APIRouter()
NOT_FOUND = Problem(404, "NOT_FOUND", "Not found")
logger = logging.getLogger("apex.ic_report")


def _ws(db, user, decision_id: int, action: str = "read") -> int:
    try:
        ws = decision_workspace(db, user, decision_id)
    except DocumentNotFound:
        raise NOT_FOUND
    if not policy.allowed(user, "read" if action == "read" else "start"):
        raise Problem(403, "FORBIDDEN", "Your role does not permit this action")
    return ws


def _report(db, user, report_id: str, action: str = "read") -> ICReport:
    r = db.query(ICReport).filter_by(public_id=report_id).first()
    if r is None or r.workspace_id not in member_workspaces(db, user):
        raise NOT_FOUND
    _ws(db, user, r.decision_id, action)
    return r


def _dispatch(db, user, r: ICReport, section_key: Optional[str] = None) -> None:
    """Generate on the durable agent-job queue (leases, retries, crash recovery). Under APP_ENV=test the same work
    runs inline so API tests are deterministic; the queued path is exercised by the agent tests."""
    if settings.APP_ENV == "test":
        if section_key is None:
            S.run_all(db, r, S.gateway_or_none(r.workspace_id) if r.generator == "llm" else None, user.id)
        else:
            S.generate_section(db, r, section_key, S.gateway_or_none(r.workspace_id) if r.generator == "llm" else None,
                               user.id)
            r.validation = S.summary(S.current_sections(db, r))
            r.status = "complete" if not r.validation["failed"] else "incomplete"
            db.commit()
        return
    from agent_runtime.service import JobService

    if section_key is not None:
        r.status = "generating"
    JobService(db).enqueue(user, "ic_report_generation", {"report_id": r.public_id, "section_key": section_key},
                           decision_id=r.decision_id, commit=False)
    db.commit()


def _view(db, r: ICReport, full: bool = True) -> dict:
    cur = S.current_sections(db, r)
    titles = S.titles(db, r)
    v = {"id": r.public_id, "decision_id": r.decision_id, "version": r.version_no, "generator": r.generator,
         "status": r.status, "recommendation": r.recommendation_basis, "validation": r.validation,
         "pack_sha256": r.pack_sha256, "pack_counts": r.pack.get("counts"),
         "consumer_data_status": (r.pack.get("consumer") or {}).get("data_status"),
         "created_at": r.created_at.isoformat() + "Z", "updated_at": r.updated_at.isoformat() + "Z",
         "progress": {"done": len(cur), "total": len(titles)}}
    v["sections"] = [{"key": k, "title": titles[k], "status": cur[k].status if k in cur else "pending",
                      "version": cur[k].version_no if k in cur else None,
                      "generator": cur[k].generator if k in cur else None,
                      "error": cur[k].error if k in cur else None,
                      "validation": cur[k].validation if k in cur else None,
                      **({"markdown": cur[k].markdown} if full and k in cur else {})} for k in titles]
    return v


def _external_llm_guard() -> None:
    """Deal data (confidential data-room content) may only reach an external model provider when the deployment
    has explicitly authorised it. Test mode uses no external provider."""
    if settings.APEX_LLM_MODE == "live" and not settings.APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED:
        raise Problem(403, "EXTERNAL_LLM_NOT_AUTHORISED", "Sending deal data to an external model is not authorised",
                      "Use generator=evidence_only, or have an administrator authorise external LLM use for deal data "
                      "(APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED).")


@router.get("/ic-reports/llm-status")
def llm_status(user=Depends(get_current_active_user)):
    available = S.llm_available()
    return {"llm_available": available, "mode": settings.APEX_LLM_MODE,
            "external_deal_data_authorised": bool(settings.APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED),
            **_attestation(),
            "note": "LLM generation available" if available else "evidence_only reports need no model"}


def _attestation() -> dict:
    """What this API process would actually call: the Anthropic endpoint kind (never the URL or a key), the
    provider:model per purpose and the global cap. The live-evaluation runner checks it before every case, so a
    process left on a local mock or another model cannot be mistaken for the evaluated one."""
    from llm_gateway import config as cfg
    from llm_gateway.providers.anthropic import DEFAULT_BASE_URL, workspace_fingerprint

    base = (getattr(settings, "ANTHROPIC_BASE_URL", None) or DEFAULT_BASE_URL).rstrip("/")
    routes = {}
    for p in ("extraction", "reasoning", "synthesis", "grader", "agent"):
        try:
            r = cfg.resolve_route(p, settings)
            routes[p] = f"{r.provider}:{r.model}"
        except Exception as e:                       # reported, never raised
            routes[p] = f"unresolved:{type(e).__name__}"
    return {"anthropic_endpoint": "official" if base == DEFAULT_BASE_URL.rstrip("/") else "local_mock",
            "routes": routes, "global_cost_cap_usd": settings.LLM_GLOBAL_COST_CAP_USD,
            "anthropic_workspace_pin": workspace_fingerprint(getattr(settings, "ANTHROPIC_EXPECTED_WORKSPACE_ID", None))}


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    generator: Literal["llm", "evidence_only"] = "evidence_only"


@router.post("/decisions/{decision_id}/ic-reports", status_code=202)
def generate(decision_id: int, body: GenerateRequest, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    ws = _ws(db, user, decision_id, "write")
    if body.generator == "llm":
        _external_llm_guard()
    try:
        r = S.create(db, ws, decision_id, user.id, body.generator)
    except S.ReportError as e:
        raise Problem(409 if e.code == "REVIEW_IN_PROGRESS" else 422, e.code, str(e))
    _dispatch(db, user, r)
    db.expire_all()
    return _view(db, db.get(ICReport, r.id), full=False)


@router.get("/decisions/{decision_id}/ic-reports")
def versions(decision_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    _ws(db, user, decision_id)
    rows = db.query(ICReport).filter_by(decision_id=decision_id).order_by(ICReport.version_no.desc()).all()
    return {"items": [_view(db, r, full=False) for r in rows]}


@router.get("/ic-reports/{report_id}")
def get_report(report_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    return _view(db, _report(db, user, report_id))


@router.get("/ic-reports/{report_id}/sections/{key}/versions")
def section_versions(report_id: str, key: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    r = _report(db, user, report_id)
    rows = db.query(ICReportSection).filter_by(report_id=r.id, section_key=key).order_by(ICReportSection.version_no).all()
    return {"items": [{"version": s.version_no, "status": s.status, "generator": s.generator, "error": s.error,
                       "markdown": s.markdown, "validation": s.validation, "created_at": s.created_at.isoformat() + "Z",
                       "created_by": s.created_by} for s in rows]}


@router.post("/ic-reports/{report_id}/sections/{key}/regenerate", status_code=202)
def regenerate(report_id: str, key: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    r = _report(db, user, report_id, "write")
    if r.generator == "llm":
        _external_llm_guard()
    if key not in S.keys(db, r):
        raise Problem(404, "UNKNOWN_SECTION", f"unknown section {key}")
    if key in LEGACY_ONLY:
        raise Problem(409, "LEGACY_SECTION", f"section {key} belongs to the earlier 16-section layout",
                      "Generate a new report version to use the 22-section layout.")
    _dispatch(db, user, r, key)
    db.expire_all()
    return _view(db, db.get(ICReport, r.id))


class EditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    markdown: str = Field(min_length=1, max_length=100_000)


@router.put("/ic-reports/{report_id}/sections/{key}")
def edit(report_id: str, key: str, body: EditRequest, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    r = _report(db, user, report_id, "write")
    try:
        s = S.edit_section(db, r, key, body.markdown, user.id)
    except S.ReportError as e:
        raise Problem(404, e.code, str(e))
    return {"key": key, "version": s.version_no, "status": s.status, "validation": s.validation}


@router.get("/ic-reports/{report_id}/evidence/{item_id}")
def evidence(report_id: str, item_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    r = _report(db, user, report_id)
    for it in r.pack["items"]:
        if it["id"] == item_id:
            return it
    raise NOT_FOUND


@router.get("/ic-reports/{report_id}/export")
def export(report_id: str, format: Literal["markdown", "docx", "pdf"] = "pdf", db: Session = Depends(get_db),
           user=Depends(get_current_active_user)):
    r = _report(db, user, report_id)
    data, media, name = S.export(db, r, format)
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ------------------------------------------------------------------------------------------- review and decision
class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["submitted", "changes_requested", "approved", "rejected", "decision_recorded", "comment"]
    rationale: Optional[str] = Field(None, max_length=20_000)
    decision: Optional[Literal["invest", "invest_with_conditions", "further_diligence", "pass"]] = None
    conditions: Optional[list[str]] = Field(None, max_length=30)


@router.get("/ic-reports/{report_id}/review")
def review_state(report_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    return RV.view(db, _report(db, user, report_id))


@router.post("/ic-reports/{report_id}/review", status_code=201)
def review(report_id: str, body: ReviewRequest, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    r = _report(db, user, report_id, "write")
    try:
        RV.act(db, r, user, body.action, rationale=body.rationale, decision=body.decision, conditions=body.conditions)
        db.commit()
    except DealError as e:
        db.rollback()
        raise Problem(e.status, e.code, e.title, e.detail)
    return RV.view(db, r)
