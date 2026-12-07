"""v2 consumer-intelligence ingestion API: portfolio-company configuration (terms,
subscriptions), the source catalog and coverage gaps, website allowlist review, manual
imports and alert-email uploads, collected items, coverage, the monthly ingestion report
and the processing hand-off for downstream intelligence.

Tenancy: every object belongs to one workspace; non-members get 404. Interim role
policy (consumer_intel/access.py) until Phase 1 Stage 1.6 replaces global roles.
No endpoint starts live collection: scheduled runs need an `active` subscription, and
activation is refused while CI_LIVE_COLLECTION is disabled.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime
from typing import Literal, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from agent_runtime.common import utcnow
from auth.dependencies import get_current_active_user
from consumer_intel import access, catalog
from consumer_intel.apify import credentials as apify_credentials
from consumer_intel.apify.ledger import total_budget, total_spend, unreviewed_overruns
from consumer_intel.apify.policy import CONFIRMATIONS as APIFY_CONFIRMATIONS
from consumer_intel.apify.policy import ApifyPolicyError, build_input, validate_actor
from consumer_intel.connectors.email_alerts import EmailRejected, parse_alert_email
from consumer_intel.connectors.imports import PRESETS, ImportRejected, read_import
from consumer_intel.fetcher import dev_environment, is_loopback
from consumer_intel.health import coverage
from consumer_intel.pipeline import IngestionRefused, finish_batch, ingest, normalize, require_secure_author_key, start_batch
from consumer_intel.reporting import monthly_report
from consumer_intel import collection_policy as CP
from consumer_intel.runner import SECRET_REF, SUBSCRIPTION_SCOPED
from consumer_intel.secrets_guard import find_secrets
from consumer_intel.web.extract import ExtractionInvalid, validate_extraction
from core.config import settings
from core.problems import Problem
from db.database import get_db
from db.models import CIAllowlistEntry, CIApifyActor, CIApifyRun, CIBatch, CICompany, CIItem, CISubscription, CITerm

router = APIRouter(prefix="/consumer-intel")
MAX_UPLOAD = 20 * 1024 * 1024
MAX_EMAILS = 50
TERM_KINDS = ("brand", "alias", "product", "competitor", "keyword", "misspelling", "campaign", "hashtag", "exclude")
IMPORT_SOURCES = ("manual_import", "social_searcher", "f5bot", "google_alerts", "talkwalker_alerts")
EMAIL_SOURCES = ("google_alerts", "talkwalker_alerts", "f5bot", "social_searcher")
DOMAIN_RX = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}(:\d{1,5})?$|"
                       r"^(127\.0\.0\.1|localhost)(:\d{1,5})?$")


def _is_ip_literal(host: str) -> bool:
    import ipaddress

    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return not (ip.is_loopback and dev_environment())        # 127.0.0.1 mocks in dev/test only


def _iso(dt):
    return dt.isoformat() + "Z" if dt else None


# ------------------------------------------------------------------ schemas
class CompanyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace_id: int
    name: str = Field(min_length=1, max_length=200)
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,79}$")


class TermCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal[TERM_KINDS]  # type: ignore[valid-type]
    value: str = Field(min_length=1, max_length=200)


class TermsBulk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    terms: list[TermCreate] = Field(min_length=1, max_length=500)


class SubscriptionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str
    label: str = Field(min_length=1, max_length=200)
    mode: Literal["automated", "manual"] = "automated"
    config: dict = Field(default_factory=dict)
    secret_ref: Optional[str] = Field(default=None, max_length=100)
    legal_basis: Optional[str] = Field(default=None, max_length=4000)
    interval_minutes: Optional[int] = Field(default=None, ge=15, le=10080)


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmations: list[str] = Field(default_factory=list)
    legal_basis: Optional[str] = Field(default=None, max_length=4000)


class AllowlistCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace_id: int
    domain: str = Field(max_length=255)
    terms_url: Optional[str] = Field(default=None, max_length=500)
    extraction: dict
    render_js: bool = False
    crawl_delay_s: float = Field(default=5.0, ge=1.0, le=600.0)
    max_pages: int = Field(default=20, ge=1, le=500)


class AllowlistApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    terms_url: str = Field(min_length=8, max_length=500)
    terms_reviewed_at: datetime
    terms_reviewer: str = Field(min_length=2, max_length=200)
    robots_reviewed_at: datetime
    review_notes: str = Field(min_length=10, max_length=4000)


class ProcessingResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: int
    status: Literal["processed", "failed", "skipped"]


class ProcessingResults(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace_id: int
    results: list[ProcessingResult] = Field(min_length=1, max_length=1000)


# ------------------------------------------------------------------ views
def _company_view(c: CICompany) -> dict:
    return {"id": c.public_id, "workspace_id": c.workspace_id, "name": c.name, "slug": c.slug, "status": c.status,
            "decision_id": c.decision_id, "created_at": _iso(c.created_at)}


def _sub_view(s: CISubscription) -> dict:
    return {"id": s.public_id, "source_id": s.source_id, "label": s.label, "mode": s.mode, "status": s.status,
            "config": s.config, "secret_configured": bool(s.secret_ref), "legal_basis": s.legal_basis,
            "approved_at": _iso(s.approved_at), "interval_minutes": s.interval_minutes,
            "next_run_at": _iso(s.next_run_at), "last_run_at": _iso(s.last_run_at)}


def _allow_view(a: CIAllowlistEntry) -> dict:
    return {"id": a.public_id, "workspace_id": a.workspace_id, "domain": a.domain, "status": a.status,
            "terms_url": a.terms_url, "terms_reviewed_at": _iso(a.terms_reviewed_at),
            "terms_reviewer": a.terms_reviewer, "robots_reviewed_at": _iso(a.robots_reviewed_at),
            "review_notes": a.review_notes, "extraction": a.extraction, "render_js": a.render_js,
            "crawl_delay_s": a.crawl_delay_s, "max_pages": a.max_pages, "approved_at": _iso(a.approved_at)}


def _item_view(i: CIItem) -> dict:
    return {"id": i.id, "source_id": i.source_id, "platform": i.platform, "discovered_via": i.discovered_via,
            "item_type": i.item_type, "external_id": i.external_id, "url": i.url, "title": i.title, "text": i.text,
            "author_key": i.author_key, "published_at": _iso(i.published_at), "collected_at": _iso(i.collected_at),
            "parent_external_id": i.parent_external_id, "thread_external_id": i.thread_external_id,
            "matched_terms": i.matched_terms, "relevance": i.relevance, "engagement": i.engagement,
            "duplicate_of_id": i.duplicate_of_id, "processing_status": i.processing_status}


def _batch_view(b: CIBatch) -> dict:
    return {"id": b.public_id, "source_id": b.source_id, "method": b.method, "status": b.status,
            "discovered": b.discovered, "collected": b.collected, "duplicates": b.duplicates,
            "unmatched": b.unmatched, "rejected": b.rejected, "failed": b.failed, "error_codes": b.error_codes,
            "source_sha256": b.source_sha256, "started_at": _iso(b.started_at), "finished_at": _iso(b.finished_at)}


# ------------------------------------------------------------------ catalog
@router.get("/sources")
def sources(user=Depends(get_current_active_user)):
    access.require_role(user, "read")
    m = catalog.manifest()
    m["live_collection"] = settings.CI_LIVE_COLLECTION == "enabled" and bool(settings.CI_LIVE_COLLECTION_APPROVED_AT)
    m["import_presets"] = {k: ("unverified" if k == "social_searcher" else "generic") for k in PRESETS}
    m["apify"] = _apify_status_view()
    return m


# ------------------------------------------------------------------ companies and terms
@router.post("/companies", status_code=201)
def create_company(body: CompanyCreate, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    access.require_workspace(db, user, body.workspace_id, "configure")
    if db.query(CICompany).filter_by(workspace_id=body.workspace_id, slug=body.slug).first():
        raise Problem(409, "DUPLICATE", "A company with this slug already exists in the workspace")
    now = utcnow()
    c = CICompany(public_id=str(uuid.uuid4()), workspace_id=body.workspace_id, name=body.name, slug=body.slug,
                  status="active", created_by=user.id, created_at=now, updated_at=now)
    db.add(c)
    db.flush()
    access.audit(db, user, c.workspace_id, c.id, "company_created", slug=c.slug)
    db.commit()
    return _company_view(c)


@router.get("/companies")
def list_companies(db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    access.require_role(user, "read")
    ws = access.member_workspaces(db, user)
    rows = db.query(CICompany).filter(CICompany.workspace_id.in_(ws)).order_by(CICompany.name).all() if ws else []
    return {"items": [_company_view(c) for c in rows]}


@router.get("/companies/{company_id}")
def get_company(company_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    c = access.company(db, user, company_id, "read")
    terms = db.query(CITerm).filter_by(company_id=c.id).order_by(CITerm.kind, CITerm.value).all()
    subs = db.query(CISubscription).filter_by(company_id=c.id).order_by(CISubscription.id).all()
    out = _company_view(c)
    out["terms"] = [{"id": t.id, "kind": t.kind, "value": t.value, "active": t.active} for t in terms]
    out["subscriptions"] = [_sub_view(s) for s in subs]
    return out


@router.post("/companies/{company_id}/terms", status_code=201)
def add_terms(company_id: str, body: TermsBulk, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    c = access.company(db, user, company_id, "configure")
    added = reactivated = 0
    for t in body.terms:
        norm = normalize(t.value)
        if not norm:
            raise Problem(422, "INVALID_TERM", "Term is empty after normalisation")
        existing = db.query(CITerm).filter_by(company_id=c.id, kind=t.kind, normalized=norm).first()
        if existing:
            if not existing.active:
                existing.active, reactivated = True, reactivated + 1
            continue
        db.add(CITerm(workspace_id=c.workspace_id, company_id=c.id, kind=t.kind, value=t.value.strip(),
                      normalized=norm, active=True, created_at=utcnow()))
        added += 1
    access.audit(db, user, c.workspace_id, c.id, "terms_added", added=added, reactivated=reactivated)
    db.commit()
    return {"added": added, "reactivated": reactivated}


@router.post("/companies/{company_id}/terms/{term_id}/deactivate")
def deactivate_term(company_id: str, term_id: int, db: Session = Depends(get_db),
                    user=Depends(get_current_active_user)):
    c = access.company(db, user, company_id, "configure")
    t = db.query(CITerm).filter_by(id=term_id, company_id=c.id).first()
    if t is None:
        raise access.NOT_FOUND
    t.active = False
    access.audit(db, user, c.workspace_id, c.id, "term_deactivated", term=t.id, kind=t.kind)
    db.commit()
    return {"id": t.id, "active": False}


# ------------------------------------------------------------------ subscriptions
def _validate_subscription(db, c: CICompany, body: SubscriptionCreate) -> None:
    try:
        src = catalog.source(body.source_id)
    except KeyError:
        raise Problem(422, "UNKNOWN_SOURCE", "Unknown source")
    from consumer_intel.connectors.registry import CONNECTORS

    if body.mode == "automated" and (not src.automated or body.source_id not in CONNECTORS):
        raise Problem(422, "MANUAL_ONLY_SOURCE", "This source has no automated connector; use manual mode",
                      manual_fallback=src.manual_fallback)
    if body.secret_ref and not SECRET_REF.match(body.secret_ref):
        raise Problem(422, "INVALID_SECRET_REF", "secret_ref must name an environment variable CI_SECRET_<NAME>")
    if len(json.dumps(body.config)) > 20000:
        raise Problem(422, "CONFIG_TOO_LARGE", "Subscription config is too large")
    leaked = find_secrets(body.config)
    if leaked:
        raise Problem(422, "SECRET_IN_CONFIG", "Secrets must be referenced by secret_ref, never stored in config",
                      fields=leaked)
    if find_secrets({"label": body.label, "legal_basis": body.legal_basis or ""}):
        raise Problem(422, "SECRET_IN_CONFIG", "Credential-like text is not accepted here")
    if body.source_id == "apify_actor":
        if body.secret_ref:
            raise Problem(422, "INVALID_SECRET_REF", "The Apify token is deployment-level; secret_ref must be empty")
        a = db.query(CIApifyActor).filter_by(public_id=str(body.config.get("actor_entry_id")),
                                             workspace_id=c.workspace_id).first()
        if a is None:
            raise Problem(422, "UNKNOWN_APIFY_ACTOR", "config.actor_entry_id must name an Actor registry entry")
        if not body.config.get("dataset_id"):
            try:
                build_input(_actor_dict(a), body.config.get("input"))
            except ApifyPolicyError as exc:
                raise Problem(422, "APIFY_INPUT_REFUSED", "Actor input refused by policy", exc.code)
    if body.source_id == "allowlisted_web":
        a = db.query(CIAllowlistEntry).filter_by(public_id=str(body.config.get("allowlist_id")),
                                                 workspace_id=c.workspace_id).first()
        if a is None:
            raise Problem(422, "UNKNOWN_ALLOWLIST_ENTRY", "config.allowlist_id must name an allowlist entry")


@router.post("/companies/{company_id}/subscriptions", status_code=201)
def create_subscription(company_id: str, body: SubscriptionCreate, db: Session = Depends(get_db),
                        user=Depends(get_current_active_user)):
    c = access.company(db, user, company_id, "configure")
    _validate_subscription(db, c, body)
    now = utcnow()
    s = CISubscription(public_id=str(uuid.uuid4()), workspace_id=c.workspace_id, company_id=c.id,
                       source_id=body.source_id, label=body.label, mode=body.mode, config=body.config,
                       secret_ref=body.secret_ref, status="inactive", legal_basis=body.legal_basis,
                       interval_minutes=body.interval_minutes, created_by=user.id, created_at=now, updated_at=now)
    db.add(s)
    db.flush()
    access.audit(db, user, c.workspace_id, c.id, "subscription_created", subscription=s.public_id,
                 source=s.source_id, mode=s.mode)
    db.commit()
    return _sub_view(s)


def _transition(db, user, sub_id: str, action: str, frm: tuple, to: str, role: str, **detail):
    s, c = access.subscription(db, user, sub_id, role)
    if s.status not in frm:
        raise Problem(409, "INVALID_STATE", f"Subscription is {s.status}", status_from=s.status)
    s.status, s.updated_at = to, utcnow()
    access.audit(db, user, c.workspace_id, c.id, action, subscription=s.public_id, **detail)
    return s, c


@router.post("/subscriptions/{sub_id}/request-activation")
def request_activation(sub_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    s, _ = _transition(db, user, sub_id, "activation_requested", ("inactive", "paused"), "pending_approval",
                       "configure")
    db.commit()
    return _sub_view(s)


@router.post("/subscriptions/{sub_id}/approve")
def approve_subscription(sub_id: str, body: Approval, db: Session = Depends(get_db),
                         user=Depends(get_current_active_user)):
    s, c = access.subscription(db, user, sub_id, "approve")
    if s.status != "pending_approval":
        raise Problem(409, "INVALID_STATE", f"Subscription is {s.status}")
    if access.last_actor(db, c.workspace_id, s.public_id, "activation_requested") == f"user:{user.id}":
        raise Problem(403, "SELF_APPROVAL", "The requester cannot approve their own activation request")
    missing = sorted(set(catalog.source(s.source_id).requires) - set(body.confirmations))
    if missing:
        raise Problem(422, "PREREQUISITES_UNCONFIRMED", "All activation prerequisites must be confirmed",
                      missing=missing)
    legal = (body.legal_basis or s.legal_basis or "").strip()
    if len(legal) < 20:
        raise Problem(422, "LEGAL_BASIS_REQUIRED", "A recorded legal basis (at least 20 characters) is required")
    s.legal_basis, s.status, s.approved_by, s.approved_at, s.updated_at = legal, "approved", user.id, utcnow(), utcnow()
    access.audit(db, user, c.workspace_id, c.id, "subscription_approved", subscription=s.public_id,
                 confirmations=sorted(body.confirmations))
    db.commit()
    return _sub_view(s)


@router.post("/subscriptions/{sub_id}/activate")
def activate_subscription(sub_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    s, c = access.subscription(db, user, sub_id, "approve")
    if s.source_id == "apify_actor" and not (s.config or {}).get("dataset_id") and not CP.LEGACY_APIFY_LIVE_STARTS:
        # it would start live Actor runs; reading an existing dataset (config.dataset_id) is still allowed
        access.audit(db, user, c.workspace_id, c.id, "activation_refused", subscription=s.public_id,
                     reason=CP.LEGACY_APIFY_DISABLED_CODE)
        db.commit()
        raise Problem(409, "APIFY_LEGACY_LIVE_COLLECTION_DISABLED",
                      "Live collection through the older Apify connector is disabled", CP.LEGACY_APIFY_DISABLED_REASON,
                      live_collection=CP.legacy_apify_live_status())
    if settings.CI_LIVE_COLLECTION != "enabled" or not settings.CI_LIVE_COLLECTION_APPROVED_AT:
        s, c = access.subscription(db, user, sub_id, "approve")
        access.audit(db, user, c.workspace_id, c.id, "activation_refused", subscription=s.public_id,
                     reason="live_collection_disabled")
        db.commit()
        raise Problem(409, "LIVE_COLLECTION_DISABLED", "Live collection has not been approved for this deployment")
    s, _ = access.subscription(db, user, sub_id, "approve")
    if s.mode != "automated":
        raise Problem(409, "MANUAL_SUBSCRIPTION", "Manual subscriptions are not scheduled")
    s, c = _transition(db, user, sub_id, "subscription_activated", ("approved", "paused"), "active", "approve")
    s.next_run_at = utcnow()
    db.commit()
    return _sub_view(s)


@router.post("/subscriptions/{sub_id}/pause")
def pause_subscription(sub_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    s, _ = _transition(db, user, sub_id, "subscription_paused", ("active", "approved", "pending_approval"), "paused",
                       "configure")
    s.next_run_at = None
    db.commit()
    return _sub_view(s)


@router.post("/subscriptions/{sub_id}/block")
def block_subscription(sub_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    s, _ = _transition(db, user, sub_id, "subscription_blocked",
                       ("inactive", "pending_approval", "approved", "active", "paused"), "blocked", "approve")
    s.next_run_at = None
    db.commit()
    return _sub_view(s)


# ------------------------------------------------------------------ Apify (inactive until approved and budgeted)
class ApifyActorCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace_id: int
    actor_id: str = Field(max_length=200)
    build: str = Field(max_length=60)
    title: str = Field(min_length=1, max_length=200)
    purpose: str = Field(min_length=10, max_length=4000)
    collection_method: Literal["official_api", "public_html", "rss"]
    platforms: list[str] = Field(min_length=1, max_length=10)
    allowed_input_hosts: list[str] = Field(min_length=1, max_length=50)
    input_template: dict = Field(default_factory=dict)
    overridable_input_keys: list[str] = Field(default_factory=list, max_length=50)
    mapping: dict
    capabilities: dict
    pricing_model: Literal["free", "pay_per_result", "pay_per_event"]
    max_charge_usd_per_run: float = Field(gt=0, le=100)
    timeout_s: int = Field(default=600, ge=60, le=3600)
    memory_mb: int = Field(default=1024, ge=128, le=4096)
    max_items: int = Field(default=1000, ge=1, le=20000)
    terms_url: Optional[str] = Field(default=None, max_length=500)
    source_code_url: Optional[str] = Field(default=None, max_length=500)


class ApifyActorApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    terms_url: str = Field(min_length=8, max_length=500)
    source_code_url: Optional[str] = Field(default=None, max_length=500)
    terms_reviewed_at: datetime
    implementation_reviewed_at: datetime
    reviewer: str = Field(min_length=2, max_length=200)
    review_notes: str = Field(min_length=20, max_length=4000)
    confirmations: list[str]


def _actor_dict(a: CIApifyActor) -> dict:
    return {c.name: getattr(a, c.name) for c in CIApifyActor.__table__.columns}


def _actor_view(a: CIApifyActor) -> dict:
    d = _actor_dict(a)
    d.pop("id")
    d["id"] = d.pop("public_id")
    for k in ("terms_reviewed_at", "implementation_reviewed_at", "approved_at", "created_at", "updated_at"):
        d[k] = _iso(d[k])
    return d


def _apify_status_view(db=None) -> dict:
    live = CP.legacy_apify_live_status()
    out = {"token": apify_credentials.status(), "total_budget_usd": total_budget(),
           "budget_approved_at": settings.APIFY_BUDGET_APPROVED_AT,
           "runs_blocked": (live["live_starts"] == "disabled" or total_budget() <= 0
                            or not apify_credentials.status()["configured"]),
           "live_collection": live, "api_contract": "unverified"}
    if db is not None:
        spent = total_spend(db)
        out["spent_or_reserved_usd"] = round(spent, 4)
        out["remaining_usd"] = round(max(0.0, total_budget() - spent), 4)
        out["unreviewed_overruns"] = unreviewed_overruns(db)
    return out


@router.get("/apify/status")
def apify_status(db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    access.require_role(user, "read")
    return _apify_status_view(db)


def _validate_actor_or_422(db, workspace_id: int, entry: dict) -> None:
    from consumer_intel.runner import approved_domains

    if find_secrets({k: entry.get(k) for k in ("input_template", "mapping", "terms_url", "source_code_url",
                                                "purpose", "title")}):
        raise Problem(422, "SECRET_IN_CONFIG", "Credential-like values are not accepted in Actor entries")
    try:
        validate_actor(entry, approved_domains(db, workspace_id), total_budget())
    except ApifyPolicyError as exc:
        raise Problem(422, "APIFY_ACTOR_REFUSED", "Actor refused by policy", exc.code)


@router.post("/apify/actors", status_code=201)
def create_apify_actor(body: ApifyActorCreate, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    access.require_workspace(db, user, body.workspace_id, "configure")
    entry = body.model_dump()
    entry["allowed_input_hosts"] = [h.strip().lower() for h in entry["allowed_input_hosts"]]
    _validate_actor_or_422(db, body.workspace_id, entry)
    if db.query(CIApifyActor).filter_by(workspace_id=body.workspace_id, actor_id=body.actor_id,
                                        build=body.build).first():
        raise Problem(409, "DUPLICATE", "This Actor build is already registered")
    now = utcnow()
    a = CIApifyActor(public_id=str(uuid.uuid4()), status="pending", created_by=user.id, created_at=now,
                     updated_at=now, **{k: v for k, v in entry.items() if k != "workspace_id"},
                     workspace_id=body.workspace_id)
    db.add(a)
    access.audit(db, user, a.workspace_id, None, "apify_actor_requested", entry=a.public_id, actor=a.actor_id,
                 build=a.build)
    db.commit()
    return _actor_view(a)


@router.get("/apify/actors")
def list_apify_actors(workspace_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    access.require_workspace(db, user, workspace_id, "read")
    rows = db.query(CIApifyActor).filter_by(workspace_id=workspace_id).order_by(CIApifyActor.id).all()
    return {"items": [_actor_view(a) for a in rows]}


def _actor_entry(db, user, entry_id: str, action: str) -> CIApifyActor:
    a = db.query(CIApifyActor).filter_by(public_id=entry_id).first()
    if a is None:
        raise access.NOT_FOUND
    access.require_workspace(db, user, a.workspace_id, action)
    return a


@router.post("/apify/actors/{entry_id}/approve")
def approve_apify_actor(entry_id: str, body: ApifyActorApproval, db: Session = Depends(get_db),
                        user=Depends(get_current_active_user)):
    a = _actor_entry(db, user, entry_id, "approve")
    if a.status != "pending":
        raise Problem(409, "INVALID_STATE", f"Entry is {a.status}")
    if a.created_by == user.id:
        raise Problem(403, "SELF_APPROVAL", "The requester cannot approve their own Actor entry")
    missing = sorted(set(APIFY_CONFIRMATIONS) - set(body.confirmations))
    if missing:
        raise Problem(422, "PREREQUISITES_UNCONFIRMED", "Every Actor review item must be confirmed", missing=missing)
    now = utcnow()
    if body.terms_reviewed_at.replace(tzinfo=None) > now or body.implementation_reviewed_at.replace(tzinfo=None) > now:
        raise Problem(422, "REVIEW_IN_FUTURE", "Review dates cannot be in the future")
    if find_secrets({"terms_url": body.terms_url, "source_code_url": body.source_code_url or "",
                     "review_notes": body.review_notes}):
        raise Problem(422, "SECRET_IN_CONFIG", "Credential-like values are not accepted in review records")
    _validate_actor_or_422(db, a.workspace_id, _actor_dict(a))     # re-check against current policy
    a.terms_url, a.source_code_url, a.reviewer, a.review_notes = (body.terms_url, body.source_code_url,
                                                                  body.reviewer, body.review_notes)
    a.terms_reviewed_at = body.terms_reviewed_at.replace(tzinfo=None)
    a.implementation_reviewed_at = body.implementation_reviewed_at.replace(tzinfo=None)
    a.status, a.approved_by, a.approved_at, a.updated_at = "approved", user.id, now, now
    access.audit(db, user, a.workspace_id, None, "apify_actor_approved", entry=a.public_id,
                 confirmations=sorted(body.confirmations))
    db.commit()
    return _actor_view(a)


@router.post("/apify/actors/{entry_id}/revoke")
def revoke_apify_actor(entry_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    a = _actor_entry(db, user, entry_id, "approve")
    a.status, a.updated_at = "revoked", utcnow()
    access.audit(db, user, a.workspace_id, None, "apify_actor_revoked", entry=a.public_id)
    db.commit()
    return _actor_view(a)


class ApifyAcknowledge(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(min_length=20, max_length=2000)


class ApifyAdjustment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace_id: int
    amount_usd: float = Field(gt=0, le=1000)
    reason: str = Field(min_length=20, max_length=2000)


@router.post("/apify/runs/{run_id}/acknowledge")
def acknowledge_apify_overrun(run_id: int, body: ApifyAcknowledge, db: Session = Depends(get_db),
                              user=Depends(get_current_active_user)):
    """An approver acknowledges a run billed above its cap. The overrun still counts in
    full against the USD budget; acknowledging only lifts the discrepancy block."""
    r = db.query(CIApifyRun).filter_by(id=run_id).first()
    if r is None:
        raise access.NOT_FOUND
    access.require_workspace(db, user, r.workspace_id, "approve")
    if r.reviewed_at is not None:
        raise Problem(409, "INVALID_STATE", "Already acknowledged")
    if find_secrets({"note": body.note}):
        raise Problem(422, "SECRET_IN_CONFIG", "Credential-like text is not accepted")
    r.reviewed_at, r.review_note = utcnow(), body.note
    access.audit(db, user, r.workspace_id, None, "apify_overrun_acknowledged", run=r.id, usage_usd=r.usage_usd,
                 cap_usd=r.charge_cap_usd)
    db.commit()
    return {"id": r.id, "reviewed_at": _iso(r.reviewed_at)}


@router.post("/apify/adjustments", status_code=201)
def record_apify_adjustment(body: ApifyAdjustment, db: Session = Depends(get_db),
                            user=Depends(get_current_active_user)):
    """Record spend Apex did not track (e.g. a Console run or delayed billing) so the
    ledger matches Apify. Adjustments only ever ADD to accounted spend."""
    access.require_workspace(db, user, body.workspace_id, "approve")
    if find_secrets({"reason": body.reason}):
        raise Problem(422, "SECRET_IN_CONFIG", "Credential-like text is not accepted")
    now = utcnow()
    r = CIApifyRun(workspace_id=body.workspace_id, actor_id="(reconciliation)", build="-", mode="adjustment",
                   status="RECORDED", charge_cap_usd=0.0, usage_usd=body.amount_usd, items_read=0, started_at=now,
                   finished_at=now, ingested_at=now, reviewed_at=now, review_note=body.reason)
    db.add(r)
    db.flush()
    access.audit(db, user, body.workspace_id, None, "apify_adjustment_recorded", run=r.id, amount_usd=body.amount_usd)
    db.commit()
    return {"id": r.id, "amount_usd": body.amount_usd}


@router.get("/apify/runs")
def list_apify_runs(workspace_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    access.require_workspace(db, user, workspace_id, "read")
    rows = db.query(CIApifyRun).filter_by(workspace_id=workspace_id).order_by(CIApifyRun.id.desc()).limit(200).all()
    return {"items": [{"id": r.id, "apify_run_id": r.apify_run_id, "dataset_id": r.dataset_id, "actor_id": r.actor_id,
                       "build": r.build, "mode": r.mode, "status": r.status, "charge_cap_usd": r.charge_cap_usd,
                       "usage_usd": r.usage_usd, "items_read": r.items_read, "started_at": _iso(r.started_at),
                       "finished_at": _iso(r.finished_at), "ingested_at": _iso(r.ingested_at),
                       "reviewed_at": _iso(r.reviewed_at)} for r in rows]}


# ------------------------------------------------------------------ allowlist
@router.post("/allowlist", status_code=201)
def create_allowlist(body: AllowlistCreate, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    access.require_workspace(db, user, body.workspace_id, "configure")
    domain = body.domain.strip().lower()
    if not DOMAIN_RX.match(domain):
        raise Problem(422, "INVALID_DOMAIN", "domain must be a bare host name (optionally host:port)")
    host_only = urlsplit("//" + domain).hostname or ""
    if (is_loopback(host_only) and not dev_environment()) or _is_ip_literal(host_only):
        raise Problem(422, "INVALID_DOMAIN", "Internal or IP-literal destinations cannot be allowlisted")
    if find_secrets({"extraction": body.extraction, "terms_url": body.terms_url or ""}):
        raise Problem(422, "SECRET_IN_CONFIG", "Credential-like values are not accepted in allowlist entries")
    try:
        validate_extraction(body.extraction)
    except (ExtractionInvalid, re.error) as exc:
        raise Problem(422, "INVALID_EXTRACTION", "Invalid extraction config", str(exc))
    if any(urlsplit(u).netloc.lower() != domain for u in body.extraction["start_urls"]):
        raise Problem(422, "START_URL_OUTSIDE_DOMAIN", "Every start URL must be on the allowlisted domain")
    if db.query(CIAllowlistEntry).filter_by(workspace_id=body.workspace_id, domain=domain).first():
        raise Problem(409, "DUPLICATE", "This domain already has an allowlist entry")
    now = utcnow()
    a = CIAllowlistEntry(public_id=str(uuid.uuid4()), workspace_id=body.workspace_id, domain=domain,
                         status="pending", terms_url=body.terms_url, extraction=body.extraction,
                         render_js=body.render_js, crawl_delay_s=body.crawl_delay_s, max_pages=body.max_pages,
                         created_by=user.id, created_at=now, updated_at=now)
    db.add(a)
    access.audit(db, user, a.workspace_id, None, "allowlist_requested", entry=a.public_id, domain=domain)
    db.commit()
    return _allow_view(a)


@router.get("/allowlist")
def list_allowlist(workspace_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    access.require_workspace(db, user, workspace_id, "read")
    rows = db.query(CIAllowlistEntry).filter_by(workspace_id=workspace_id).order_by(CIAllowlistEntry.domain).all()
    return {"items": [_allow_view(a) for a in rows]}


@router.post("/allowlist/{entry_id}/approve")
def approve_allowlist(entry_id: str, body: AllowlistApproval, db: Session = Depends(get_db),
                      user=Depends(get_current_active_user)):
    a = access.allowlist_entry(db, user, entry_id, "approve")
    if a.status != "pending":
        raise Problem(409, "INVALID_STATE", f"Entry is {a.status}")
    if a.created_by == user.id:
        raise Problem(403, "SELF_APPROVAL", "The requester cannot approve their own allowlist entry")
    if find_secrets({"terms_url": body.terms_url, "review_notes": body.review_notes}):
        raise Problem(422, "SECRET_IN_CONFIG", "Credential-like values are not accepted in review records")
    if not body.terms_url.startswith(("https://", "http://")):
        raise Problem(422, "INVALID_TERMS_URL", "terms_url must be an http(s) URL")
    now = utcnow()
    if body.terms_reviewed_at.replace(tzinfo=None) > now or body.robots_reviewed_at.replace(tzinfo=None) > now:
        raise Problem(422, "REVIEW_IN_FUTURE", "Review dates cannot be in the future")
    a.terms_url, a.terms_reviewer, a.review_notes = body.terms_url, body.terms_reviewer, body.review_notes
    a.terms_reviewed_at = body.terms_reviewed_at.replace(tzinfo=None)
    a.robots_reviewed_at = body.robots_reviewed_at.replace(tzinfo=None)
    a.status, a.approved_by, a.approved_at, a.updated_at = "approved", user.id, now, now
    access.audit(db, user, a.workspace_id, None, "allowlist_approved", entry=a.public_id, domain=a.domain)
    db.commit()
    return _allow_view(a)


@router.post("/allowlist/{entry_id}/revoke")
def revoke_allowlist(entry_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    a = access.allowlist_entry(db, user, entry_id, "approve")
    a.status, a.updated_at = "revoked", utcnow()
    access.audit(db, user, a.workspace_id, None, "allowlist_revoked", entry=a.public_id, domain=a.domain)
    db.commit()
    return _allow_view(a)


# ------------------------------------------------------------------ manual ingestion
async def _read_limited(upload: UploadFile, limit: int = MAX_UPLOAD) -> bytes:
    data = await upload.read(limit + 1)
    if len(data) > limit:
        raise Problem(413, "TOO_LARGE", "Upload is too large")
    return data


@router.post("/companies/{company_id}/imports", status_code=201)
async def import_file(company_id: str, file: UploadFile = File(...), source_id: str = Form("manual_import"),
                      format: Literal["csv", "json"] = Form(...), preset: str = Form("generic"),
                      mapping: Optional[str] = Form(None), default_platform: Optional[str] = Form(None),
                      db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    c = access.company(db, user, company_id, "configure")
    try:
        require_secure_author_key()
    except IngestionRefused as exc:
        raise Problem(503, "INGESTION_NOT_CONFIGURED", "Consumer-intelligence ingestion is not configured", exc.code)
    if source_id not in IMPORT_SOURCES:
        raise Problem(422, "UNKNOWN_SOURCE", "Imports are accepted for: " + ", ".join(IMPORT_SOURCES))
    if preset not in PRESETS:
        raise Problem(422, "UNKNOWN_PRESET", "Unknown import preset")
    try:
        explicit = json.loads(mapping) if mapping else None
        if explicit is not None and not isinstance(explicit, dict):
            raise ValueError
    except ValueError:
        raise Problem(422, "INVALID_MAPPING", "mapping must be a JSON object of field -> column")
    data = await _read_limited(file)
    try:
        items, info = read_import(data, format, preset=preset, mapping=explicit,
                                  default_platform=(default_platform or "")[:40] or None)
    except ImportRejected as exc:
        raise Problem(422, "IMPORT_REJECTED", "Import rejected", exc.code)
    except (ValueError, UnicodeDecodeError):
        raise Problem(422, "IMPORT_UNPARSEABLE", "The file could not be parsed as " + format)
    sha = hashlib.sha256(data).hexdigest()
    batch = start_batch(db, c, source_id, "import", created_by=user.id, source_sha256=sha)
    result = ingest(db, c, batch, items, discovered_via=f"import:{source_id}",
                    require_match=source_id not in SUBSCRIPTION_SCOPED)
    for code, n in info["problems"].items():
        result.errors[code] = result.errors.get(code, 0) + n
        if code == "row_without_content":
            batch.rejected += n
    finish_batch(db, result)
    access.audit(db, user, c.workspace_id, c.id, "import", batch=batch.public_id, source=source_id, sha256=sha,
                 rows=info["rows"], collected=batch.collected)
    db.commit()
    out = _batch_view(batch)
    out["mapped_columns"] = info["mapped_columns"]
    out["preset_verified"] = preset != "social_searcher"
    return out


@router.post("/companies/{company_id}/emails", status_code=201)
async def upload_emails(company_id: str, files: list[UploadFile] = File(...), source_id: Optional[str] = Form(None),
                        db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    c = access.company(db, user, company_id, "configure")
    try:
        require_secure_author_key()
    except IngestionRefused as exc:
        raise Problem(503, "INGESTION_NOT_CONFIGURED", "Consumer-intelligence ingestion is not configured", exc.code)
    if source_id is not None and source_id not in EMAIL_SOURCES:
        raise Problem(422, "UNKNOWN_SOURCE", "Email ingestion supports: " + ", ".join(EMAIL_SOURCES))
    if len(files) > MAX_EMAILS:
        raise Problem(413, "TOO_MANY_FILES", f"At most {MAX_EMAILS} emails per upload")
    parsed: dict[str, list] = {}
    rejected: dict[str, int] = {}
    hasher = hashlib.sha256()
    for f in files:
        data = await _read_limited(f, 2 * 1024 * 1024 + 1)
        hasher.update(data)
        try:
            src, items = parse_alert_email(data, expected_source=source_id)
        except EmailRejected as exc:
            rejected[exc.code] = rejected.get(exc.code, 0) + 1
            continue
        parsed.setdefault(src, []).extend(items)
    batches = []
    for src, items in parsed.items():
        batch = start_batch(db, c, src, "email", created_by=user.id, source_sha256=hasher.hexdigest())
        result = ingest(db, c, batch, items, discovered_via=f"email:{src}", require_match=src not in SUBSCRIPTION_SCOPED)
        finish_batch(db, result)
        batches.append(_batch_view(batch))
    access.audit(db, user, c.workspace_id, c.id, "email_upload", files=len(files), rejected=rejected,
                 batches=[b["id"] for b in batches])
    db.commit()
    return {"batches": batches, "rejected": rejected}


# ------------------------------------------------------------------ reading
@router.get("/companies/{company_id}/items")
def list_items(company_id: str, platform: Optional[str] = None, item_type: Optional[str] = None,
               processing_status: Optional[str] = None, include_duplicates: bool = False,
               limit: int = Query(100, ge=1, le=500), after_id: int = Query(0, ge=0),
               db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    c = access.company(db, user, company_id, "read")
    q = db.query(CIItem).filter(CIItem.company_id == c.id, CIItem.id > after_id)
    if platform:
        q = q.filter(CIItem.platform == platform)
    if item_type:
        q = q.filter(CIItem.item_type == item_type)
    if processing_status:
        q = q.filter(CIItem.processing_status == processing_status)
    if not include_duplicates:
        q = q.filter(CIItem.duplicate_of_id.is_(None))
    rows = q.order_by(CIItem.id).limit(limit).all()
    return {"items": [_item_view(i) for i in rows], "next_after_id": rows[-1].id if len(rows) == limit else None}


@router.get("/companies/{company_id}/batches")
def list_batches(company_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    c = access.company(db, user, company_id, "read")
    rows = db.query(CIBatch).filter_by(company_id=c.id).order_by(CIBatch.id.desc()).limit(200).all()
    return {"items": [_batch_view(b) for b in rows]}


@router.get("/companies/{company_id}/coverage")
def company_coverage(company_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    return coverage(db, access.company(db, user, company_id, "read"))


@router.get("/companies/{company_id}/reports/monthly")
def company_monthly(company_id: str, month: str = Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
                    db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    return monthly_report(db, access.company(db, user, company_id, "read"), month)


# ------------------------------------------------------------------ analysis and diligence bridge
class DealLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision_id: Optional[int] = None      # null unlinks


@router.get("/deals/{decision_id}")
def deal_consumer_intel(decision_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    """The consumer-intelligence company feeding this deal (if any) and its current insights."""
    from consumer_intel.analysis import insights
    from docintel.service import DocumentNotFound, decision_workspace

    try:
        ws = decision_workspace(db, user, decision_id)
    except DocumentNotFound:
        raise access.NOT_FOUND
    access.require_role(user, "read")
    c = db.query(CICompany).filter_by(workspace_id=ws, decision_id=decision_id).first()
    if c is None:
        return {"company": None}
    return {"company": _company_view(c), "insights": insights(db, c), "coverage": coverage(db, c)}


@router.post("/companies/{company_id}/analyse")
def analyse_company(company_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    from consumer_intel.analysis import analyse_pending

    c = access.company(db, user, company_id, "configure")
    out = analyse_pending(db, c)
    access.audit(db, user, c.workspace_id, c.id, "analysis_run", **out)
    db.commit()
    return out


@router.get("/companies/{company_id}/insights")
def company_insights(company_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    from consumer_intel.analysis import insights

    c = access.company(db, user, company_id, "read")
    out = insights(db, c)
    out["coverage"] = coverage(db, c)
    return out


@router.post("/companies/{company_id}/link-deal")
def link_deal(company_id: str, body: DealLink, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    from db.models import Decision

    c = access.company(db, user, company_id, "configure")
    if body.decision_id is not None:
        d = db.get(Decision, body.decision_id)
        if d is None or d.workspace_id != c.workspace_id:      # same tenant only; 404 like any foreign object
            raise access.NOT_FOUND
        other = db.query(CICompany).filter(CICompany.decision_id == body.decision_id, CICompany.id != c.id).first()
        if other is not None:
            raise Problem(409, "DEAL_ALREADY_LINKED", "Another consumer-intelligence company feeds this deal")
    c.decision_id, c.updated_at = body.decision_id, utcnow()
    access.audit(db, user, c.workspace_id, c.id, "deal_linked", decision_id=body.decision_id)
    db.commit()
    return {"company": c.public_id, "decision_id": c.decision_id}


@router.post("/companies/{company_id}/evidence-pack", status_code=201)
def evidence_pack(company_id: str, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    from consumer_intel.diligence_bridge import PackError, publish_evidence_pack

    c = access.company(db, user, company_id, "configure")
    try:
        require_secure_author_key()
        out = publish_evidence_pack(db, user, c)
    except PackError as exc:
        raise Problem(409, exc.code.upper(), "Evidence pack not published", exc.code)
    except IngestionRefused as exc:
        raise Problem(503, "INGESTION_NOT_CONFIGURED", "Consumer-intelligence ingestion is not configured", exc.code)
    access.audit(db, user, c.workspace_id, c.id, "evidence_pack_published", document=out["document_id"],
                 version=out["version_id"], items=out["items_included"])
    db.commit()
    return out


# ------------------------------------------------------------------ processing hand-off
@router.get("/processing/pending")
def pending_items(workspace_id: int, limit: int = Query(200, ge=1, le=1000), db: Session = Depends(get_db),
                  user=Depends(get_current_active_user)):
    access.require_workspace(db, user, workspace_id, "configure")
    rows = (db.query(CIItem).filter(CIItem.workspace_id == workspace_id, CIItem.processing_status == "pending",
                                    CIItem.duplicate_of_id.is_(None)).order_by(CIItem.id).limit(limit).all())
    return {"items": [_item_view(i) for i in rows]}


@router.post("/processing/results")
def processing_results(body: ProcessingResults, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    access.require_workspace(db, user, body.workspace_id, "configure")
    ids = {r.item_id: r.status for r in body.results}
    rows = db.query(CIItem).filter(CIItem.workspace_id == body.workspace_id, CIItem.id.in_(ids)).all()
    if len(rows) != len(ids):
        raise access.NOT_FOUND
    for i in rows:
        i.processing_status = ids[i.id]
    access.audit(db, user, body.workspace_id, None, "processing_results", count=len(rows))
    db.commit()
    return {"updated": len(rows)}
