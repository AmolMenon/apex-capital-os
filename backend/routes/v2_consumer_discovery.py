"""v2 autonomous consumer discovery API: start / monitor / cancel / re-run collection, browse the review
database, read and export the Consumer Intelligence Report.

Live runs need APIFY_API_TOKEN (or APIFY_AUTH_MODE=proxy behind a credential-injecting HTTPS proxy) in the backend environment and an explicit spend confirmation equal to the
run's spend cap; without the token the run is recorded as blocked_config and no Actor is started. Mock
runs (development/test only) use the same code path against a synthetic Apify transport and every record
is labelled synthetic. Tenant-scoped; Viewer read-only, Founder no access (diligence/policy.py).
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from consumer_intel import collection_policy as CP
from consumer_intel.discovery import config as CF
from consumer_intel.discovery import coverage as CV
from consumer_intel.discovery import orchestrator as OR
from consumer_intel.discovery import report as RP
from consumer_intel.discovery import runner
from consumer_intel.discovery.apify_api import auth_status
from core.problems import Problem
from db.database import get_db
from db.models import CICollectionJob, CICompany, CIDiscoveryRun, CIItem, CIItemAnalysis, CIReviewMeta
from diligence import policy
from docintel.service import DocumentNotFound, decision_workspace, member_workspaces
from reports import export as EX

router = APIRouter()
NOT_FOUND = Problem(404, "NOT_FOUND", "Not found")


def _ws(db, user, decision_id: int, action: str = "read") -> int:
    try:
        ws = decision_workspace(db, user, decision_id)
    except DocumentNotFound:
        raise NOT_FOUND
    if not policy.allowed(user, "read" if action == "read" else "start"):
        raise Problem(403, "FORBIDDEN", "Your role does not permit this action")
    return ws


def _run(db, user, run_id: str, action: str = "read") -> CIDiscoveryRun:
    r = db.query(CIDiscoveryRun).filter_by(public_id=run_id).first()
    if r is None or r.workspace_id not in member_workspaces(db, user):
        raise NOT_FOUND
    _ws(db, user, r.decision_id, action)
    return r


def _view(db, r: CIDiscoveryRun, jobs: bool = True) -> dict:
    v = RP._run_view(r)
    v["inputs"], v["discovered"] = r.inputs, r.discovered
    v["live_verified"] = _live_verified(db, r.id)
    if jobs:
        v["jobs"] = [RP._job_view(j) for j in db.query(CICollectionJob).filter_by(run_id=r.id).order_by(CICollectionJob.id)]
        v["coverage"] = CV.counts(j["status"] for j in v["jobs"] if j["phase"] == "collection")
        v["coverage_labels"] = dict(CV.COVERAGE_LABELS)
    return v


def _live_verified(db, run_id: Optional[int] = None) -> bool:
    """True only when a live Apify run has succeeded AND its dataset was retrieved (records_retrieved > 0)."""
    q = db.query(CICollectionJob.id).filter(CICollectionJob.collection_mode == "live",
                                            CICollectionJob.status.in_(("succeeded", "partial")),
                                            CICollectionJob.records_retrieved > 0)
    if run_id:
        q = q.filter(CICollectionJob.run_id == run_id)
    return q.first() is not None


@router.get("/consumer-discovery/status")
def status(db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    reg, unsupported = CF.load_registry()
    ws = member_workspaces(db, user)
    verified = db.query(CICollectionJob.id).filter(CICollectionJob.workspace_id.in_(ws or {0}),
                                                   CICollectionJob.collection_mode == "live",
                                                   CICollectionJob.status.in_(("succeeded", "partial")),
                                                   CICollectionJob.records_retrieved > 0).first() is not None
    auth = auth_status()
    return {"apify_token_configured": auth["configured"], "apify_auth_mode": auth["mode"],
            "live_collection_verified": verified,
            "live_status_note": "Live Apify integration is verified only after a live Actor run has succeeded and its "
                                "dataset was retrieved." if not verified else "A live Actor run and dataset retrieval have "
                                                                               "succeeded in this workspace.",
            "mock_available": runner.settings.APP_ENV in ("development", "test"),
            "actors": {k: {"actor_id": a.actor_id, "purpose": a.purpose, "platform": a.platform, "enabled": a.enabled,
                           "max_items": a.max_items, "max_charge_usd": str(a.max_charge_usd),
                           "pricing": a.pricing.as_dict(),
                           "policy_status": CP.planning_refusal(k, a.platform) or "in policy"} for k, a in reg.items()},
            "unsupported_sources": unsupported, "default_limits": CF.limits().as_dict(), "hard_limits": CF.HARD.as_dict(),
            "collection_policy": CP.summary(),
            "live_runs_note": "Live collection needs collection-specific approvals, supplied by an operator through "
                              "scripts/apify_live_test.py collect; this endpoint does not accept approvals."}


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    brand: str = Field(min_length=1, max_length=200)
    website: Optional[str] = Field(default=None, max_length=500)
    products: list[str] = Field(default_factory=list, max_length=20)
    category: Optional[str] = Field(default=None, max_length=80)
    competitors: list[str] = Field(default_factory=list, max_length=20)
    geography: str = Field(default="IN", max_length=8)
    date_from: Optional[str] = Field(default=None, max_length=10)
    date_to: Optional[str] = Field(default=None, max_length=10)
    mode: Literal["live", "mock"] = "live"
    limits: Optional[dict] = None
    confirm_spend_usd: Optional[str] = Field(default=None, max_length=12)


@router.post("/decisions/{decision_id}/consumer-discovery/runs", status_code=202)
def start(decision_id: int, body: StartRequest, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    ws = _ws(db, user, decision_id, "write")
    try:
        run = OR.create_run(db, user.id, ws, decision_id, body.model_dump(exclude={"mode", "limits", "confirm_spend_usd"}),
                            body.mode, body.limits, body.confirm_spend_usd)
    except OR.StartError as e:
        db.rollback()
        raise Problem(422, e.code, str(e))
    except ValueError as e:
        db.rollback()
        raise Problem(422, "INVALID_LIMITS", str(e))
    if run.status == "queued":
        runner.submit(run.public_id)
        db.expire_all()
    return _view(db, db.get(CIDiscoveryRun, run.id))


@router.get("/decisions/{decision_id}/consumer-discovery/runs")
def runs(decision_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    _ws(db, user, decision_id)
    rows = db.query(CIDiscoveryRun).filter_by(decision_id=decision_id).order_by(CIDiscoveryRun.id.desc()).all()
    return {"items": [_view(db, r, jobs=False) for r in rows]}


@router.get("/consumer-discovery/runs/{run_id}")
def get_run(run_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    return _view(db, _run(db, user, run_id))


@router.post("/consumer-discovery/runs/{run_id}/cancel")
def cancel(run_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    r = _run(db, user, run_id, "write")
    if r.status in ("queued", "discovering", "collecting"):
        r.status = "cancelled"
        db.commit()
    return _view(db, r)


@router.post("/consumer-discovery/runs/{run_id}/rerun", status_code=202)
def rerun(run_id: str, body: Optional[dict] = None, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    """Re-run collection with the same inputs (incremental: already-collected records are linked as duplicates)."""
    r = _run(db, user, run_id, "write")
    body = body or {}
    try:
        new = OR.create_run(db, user.id, r.workspace_id, r.decision_id, dict(r.inputs), r.mode,
                            {k: v for k, v in r.limits.items()}, body.get("confirm_spend_usd"))
    except OR.StartError as e:
        db.rollback()
        raise Problem(422, e.code, str(e))
    if new.status == "queued":
        runner.submit(new.public_id)
        db.expire_all()
    return _view(db, db.get(CIDiscoveryRun, new.id))


def _company(db, ws: int, decision_id: int) -> CICompany:
    co = db.query(CICompany).filter_by(workspace_id=ws, decision_id=decision_id).order_by(CICompany.id).first()
    if co is None:
        raise Problem(404, "NO_CONSUMER_DATA", "No consumer intelligence has been collected for this deal")
    return co


@router.get("/decisions/{decision_id}/consumer-discovery/reviews")
def reviews(decision_id: int, platform: Optional[str] = None, product: Optional[str] = None,
            sentiment: Optional[str] = None, method: Optional[str] = None, q: Optional[str] = None,
            competitor: Optional[bool] = None, limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0),
            db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    ws = _ws(db, user, decision_id)
    co = _company(db, ws, decision_id)
    qry = (db.query(CIItem, CIItemAnalysis, CIReviewMeta)
           .outerjoin(CIItemAnalysis, CIItemAnalysis.item_id == CIItem.id)
           .outerjoin(CIReviewMeta, CIReviewMeta.item_id == CIItem.id)
           .filter(CIItem.company_id == co.id))
    if platform:
        qry = qry.filter(CIItem.platform == platform)
    if product:
        qry = qry.filter(CIReviewMeta.product == product)
    if sentiment:
        qry = qry.filter(CIItemAnalysis.sentiment == sentiment)
    if method:
        qry = qry.filter(CIReviewMeta.collection_method == method)
    if competitor is not None:
        qry = qry.filter(CIReviewMeta.competitor.isnot(None) if competitor else CIReviewMeta.competitor.is_(None))
    if q:
        qry = qry.filter(CIItem.text.ilike(f"%{q[:100]}%"))
    total = qry.count()
    out = []
    for it, a, m in qry.order_by(CIItem.id.desc()).offset(offset).limit(limit):
        out.append({"id": it.id, "platform": it.platform, "item_type": it.item_type, "title": it.title, "text": it.text,
                    "url": it.url, "source_url": m.source_url if m else None,
                    "published_at": it.published_at.isoformat() if it.published_at else None,
                    "collected_at": it.collected_at.isoformat() + "Z", "author": it.author_key and it.author_key[:12],
                    "duplicate_of": it.duplicate_of_id, "sentiment": a.sentiment if a else None,
                    "aspects": a.aspects if a else None, "analysis_label": "rule-based classification (not verified)",
                    "rating": str(m.rating) if m and m.rating is not None else None,
                    "rating_scale": str(m.rating_scale) if m and m.rating_scale is not None else None,
                    "product": m.product if m else None, "competitor": m.competitor if m else None,
                    "brand": m.brand if m else None, "source_review_id": m.source_review_id if m else None,
                    "actor_id": m.actor_id if m else None, "actor_run_id": m.actor_run_id if m else None,
                    "dataset_id": m.dataset_id if m else None,
                    "collection_method": m.collection_method if m else "import/other",
                    "verification_status": m.verification_status if m else "unverified",
                    "analysis_status": it.processing_status})
    return {"items": out, "total": total, "company_id": co.public_id}


@router.get("/decisions/{decision_id}/consumer-discovery/report")
def report(decision_id: int, format: Literal["json", "markdown", "docx", "pdf"] = "json",
           db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    ws = _ws(db, user, decision_id)
    co = _company(db, ws, decision_id)
    rep = RP.build(db, co)
    if format == "json":
        return rep
    md = RP.to_markdown(rep)
    name = f"consumer-intelligence-{co.slug}"
    if format == "markdown":
        return Response(md, media_type="text/markdown; charset=utf-8")
    if format == "docx":
        return Response(EX.to_docx(md, f"Consumer Intelligence Report: {co.name}"),
                        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers={"Content-Disposition": f'attachment; filename="{name}.docx"'})
    return Response(EX.to_pdf(md, f"Consumer Intelligence Report: {co.name}"), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{name}.pdf"'})
