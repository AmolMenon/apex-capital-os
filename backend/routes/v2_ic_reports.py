"""v2 IC report API: generate (versioned), monitor, preview, regenerate or edit one section, inspect the
evidence behind any citation, export Markdown / DOCX / PDF.

Generation runs off the request thread (inline in APP_ENV=test). With generator=llm, a missing or failing
LLM marks the affected sections FAILED with the error (no placeholder content); generator=evidence_only
needs no model. Tenant-scoped; Viewer read-only, Founder no access.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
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
from reports.ic import service as S
from reports.ic.sections import ORDER, SECTIONS

router = APIRouter()
NOT_FOUND = Problem(404, "NOT_FOUND", "Not found")
TITLES = {s.key: f"{s.number}. {s.title}" for s in SECTIONS} | {"appendices": "16. Appendices"}
logger = logging.getLogger("apex.ic_report")
_POOL: Optional[ThreadPoolExecutor] = None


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


def _in_background(fn, *args) -> None:
    global _POOL
    if settings.APP_ENV == "test":
        fn(*args)
        return
    if _POOL is None:
        _POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ic-report")
    _POOL.submit(fn, *args)


def _run_all(report_public_id: str, user_id: int) -> None:
    from db.database import SessionLocal

    db = SessionLocal()
    try:
        r = db.query(ICReport).filter_by(public_id=report_public_id).one()
        S.run_all(db, r, S.gateway_or_none() if r.generator == "llm" else None, user_id)
    except Exception:  # pragma: no cover - logged; the report keeps its last recorded status
        logger.exception("IC report %s generation crashed", report_public_id)
    finally:
        db.close()


def _regen(report_public_id: str, key: str, user_id: int) -> None:
    from db.database import SessionLocal

    db = SessionLocal()
    try:
        r = db.query(ICReport).filter_by(public_id=report_public_id).one()
        S.generate_section(db, r, key, S.gateway_or_none() if r.generator == "llm" else None, user_id)
        cur = S.current_sections(db, r)
        r.validation = S.summary(cur)
        failed = r.validation["failed"]
        r.status = "complete" if not failed else "incomplete"
        db.commit()
    finally:
        db.close()


def _view(db, r: ICReport, full: bool = True) -> dict:
    cur = S.current_sections(db, r)
    v = {"id": r.public_id, "decision_id": r.decision_id, "version": r.version_no, "generator": r.generator,
         "status": r.status, "recommendation": r.recommendation_basis, "validation": r.validation,
         "pack_sha256": r.pack_sha256, "pack_counts": r.pack.get("counts"),
         "consumer_data_status": (r.pack.get("consumer") or {}).get("data_status"),
         "created_at": r.created_at.isoformat() + "Z", "updated_at": r.updated_at.isoformat() + "Z",
         "progress": {"done": len(cur), "total": len(ORDER)}}
    v["sections"] = [{"key": k, "title": TITLES[k], "status": cur[k].status if k in cur else "pending",
                      "version": cur[k].version_no if k in cur else None,
                      "generator": cur[k].generator if k in cur else None,
                      "error": cur[k].error if k in cur else None,
                      "validation": cur[k].validation if k in cur else None,
                      **({"markdown": cur[k].markdown} if full and k in cur else {})} for k in ORDER]
    return v


@router.get("/ic-reports/llm-status")
def llm_status(user=Depends(get_current_active_user)):
    gw = S.gateway_or_none()
    return {"llm_available": gw is not None, "mode": settings.APEX_LLM_MODE,
            "note": "evidence_only reports need no model" if gw is None else "LLM generation available"}


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    generator: Literal["llm", "evidence_only"] = "evidence_only"


@router.post("/decisions/{decision_id}/ic-reports", status_code=202)
def generate(decision_id: int, body: GenerateRequest, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    ws = _ws(db, user, decision_id, "write")
    r = S.create(db, ws, decision_id, user.id, body.generator)
    _in_background(_run_all, r.public_id, user.id)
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
    if key not in ORDER:
        raise Problem(404, "UNKNOWN_SECTION", f"unknown section {key}")
    _in_background(_regen, r.public_id, key, user.id)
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
