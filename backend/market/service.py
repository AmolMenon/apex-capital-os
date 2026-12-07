"""Competitive landscape per deal: a competitor register with basis and sources, import of the competitors a
diligence run cited from the data room, and a comparison view.

Facts about a competitor are only what the analyst entered with a basis, or what a diligence run quoted from the
data room (imported as management_claim, with the quote and its document as the source). Nothing is looked up.
"""
from __future__ import annotations

import re
import uuid
from decimal import Decimal
from typing import Optional

from agent_runtime.common import utcnow
from db import models as m
from deals.service import DealError, _num, _plain, record

FIELDS = ("name", "website", "category", "business_model", "hq_country", "founded_year", "stage", "total_funding",
          "revenue", "revenue_period", "currency", "price_tier", "channels", "positioning", "strengths",
          "weaknesses", "is_direct", "basis", "sources")
TEXT_LIMITS = {"name": 200, "website": 300, "category": 120, "business_model": 40, "hq_country": 80, "stage": 60,
               "revenue_period": 40}


def name_key(name: str) -> str:
    base = re.sub(r"\b(pvt|private|ltd|limited|inc|llp|co|company|technologies|labs)\b\.?", " ", name.lower())
    return " ".join(re.sub(r"[^a-z0-9]+", " ", base).split())[:200]


def _validate(values: dict, *, creating: bool) -> dict:
    out = {}
    for k, v in values.items():
        if k not in FIELDS:
            raise DealError(422, "UNKNOWN_FIELD", "Unknown field", k)
        if isinstance(v, str):
            v = v.strip() or None
        if k in TEXT_LIMITS and v is not None and len(v) > TEXT_LIMITS[k]:
            raise DealError(422, "TOO_LONG", f"{k} is too long", f"at most {TEXT_LIMITS[k]} characters")
        if k in ("total_funding", "revenue"):
            v = _num(v)
        elif k == "founded_year" and v is not None:
            if not isinstance(v, int) or not 1800 <= v <= 2100:
                raise DealError(422, "INVALID_YEAR", "Founded year is not a plausible year", str(v))
        elif k == "currency" and v is not None:
            if not re.fullmatch(r"[A-Za-z]{3}", v):
                raise DealError(422, "INVALID_CURRENCY", "Currency must be an ISO code", v)
            v = v.upper()
        elif k == "price_tier" and v is not None and v not in m.COMPETITOR_PRICE_TIERS:
            raise DealError(422, "INVALID_PRICE_TIER", "Unknown price tier", f"one of {', '.join(m.COMPETITOR_PRICE_TIERS)}")
        elif k == "basis" and v not in m.COMPETITOR_BASIS:
            raise DealError(422, "INVALID_BASIS", "Unknown basis", f"one of {', '.join(m.COMPETITOR_BASIS)}")
        elif k == "channels":
            if v is None:
                v = []
            if not isinstance(v, list) or not all(isinstance(c, str) and c.strip() for c in v):
                raise DealError(422, "INVALID_CHANNELS", "Channels must be a list of names")
            v = sorted({c.strip()[:60] for c in v})
        elif k == "sources":
            v = _sources(v)
        elif k == "is_direct":
            v = bool(v)
        out[k] = v
    if creating:
        if not out.get("name"):
            raise DealError(422, "NAME_REQUIRED", "A competitor needs a name")
        out.setdefault("basis", "analyst_input")
        out.setdefault("channels", [])
        out.setdefault("sources", [])
        out.setdefault("is_direct", True)
    return out


def _check_currency(c: m.MarketCompetitor) -> None:
    if (c.revenue is not None or c.total_funding is not None) and not c.currency:
        raise DealError(422, "CURRENCY_REQUIRED", "Amounts need a currency")


def _sources(v) -> list[dict]:
    if v is None:
        return []
    if not isinstance(v, list):
        raise DealError(422, "INVALID_SOURCES", "Sources must be a list")
    out = []
    for s in v:
        if not isinstance(s, dict) or s.get("type") not in ("document", "url", "note"):
            raise DealError(422, "INVALID_SOURCES", "Each source needs a type: document, url or note")
        if s["type"] == "url" and not re.match(r"^https?://", str(s.get("url") or "")):
            raise DealError(422, "INVALID_SOURCES", "A url source needs an http(s) url")
        if s["type"] == "note" and not (s.get("text") or "").strip():
            raise DealError(422, "INVALID_SOURCES", "A note source needs text")
        if s["type"] == "document" and not (s.get("document_id") or s.get("segment_id")):
            raise DealError(422, "INVALID_SOURCES", "A document source needs a document or segment id")
        out.append({k: (str(val)[:1000] if isinstance(val, str) else val) for k, val in s.items()
                    if k in ("type", "url", "text", "document_id", "segment_id", "filename", "quote", "accessed_on")})
    return out


def _check_sources_in_deal(db, decision: m.Decision, sources: list[dict]) -> None:
    for s in sources:
        if s["type"] != "document":
            continue
        if s.get("segment_id") is not None:
            seg = db.get(m.DocSegment, int(s["segment_id"])) if str(s["segment_id"]).isdigit() else None
            if seg is None or seg.decision_id != decision.id:
                raise DealError(422, "SOURCE_NOT_IN_DEAL", "A cited segment is not a document of this deal")
        elif s.get("document_id"):
            d = db.query(m.DocDocument).filter_by(public_id=str(s["document_id"])).first()
            if d is None or d.decision_id != decision.id:
                raise DealError(422, "SOURCE_NOT_IN_DEAL", "A cited document is not in this deal")


def competitor_view(c: m.MarketCompetitor) -> dict:
    return {"id": c.public_id, **{k: _plain(getattr(c, k)) for k in FIELDS}, "active": c.active,
            "version_no": c.version_no, "diligence_ref": c.diligence_ref, "created_at": c.created_at.isoformat(),
            "updated_at": c.updated_at.isoformat(), "evidenced": bool(c.sources)}


def add_competitor(db, decision: m.Decision, actor_id: Optional[int], values: dict, *,
                   sources_from_run: bool = False) -> m.MarketCompetitor:
    """sources_from_run: the sources are quotes a validated diligence run of this deal already resolved."""
    vals = _validate(values, creating=True)
    if not sources_from_run:
        _check_sources_in_deal(db, decision, vals["sources"])
    key = name_key(vals["name"])
    if not key:
        raise DealError(422, "NAME_REQUIRED", "A competitor needs a name")
    if db.query(m.MarketCompetitor).filter_by(decision_id=decision.id, name_key=key).first():
        raise DealError(409, "DUPLICATE_COMPETITOR", "This competitor is already in the landscape", vals["name"])
    now = utcnow()
    c = m.MarketCompetitor(public_id=str(uuid.uuid4()), workspace_id=decision.workspace_id, decision_id=decision.id,
                           name_key=key, active=True, version_no=1, created_by=actor_id, created_at=now,
                           updated_at=now, **vals)
    _check_currency(c)
    db.add(c)
    db.flush()
    record(db, decision, actor_id, "competitor_added", f"Competitor added: {c.name}",
           {"competitor_id": c.public_id, "basis": c.basis})
    return c


def update_competitor(db, decision: m.Decision, actor_id: Optional[int], c: m.MarketCompetitor, values: dict,
                      expected_version: Optional[int]) -> m.MarketCompetitor:
    if expected_version is not None and expected_version != c.version_no:
        raise DealError(409, "VERSION_CONFLICT", "The competitor was changed by someone else",
                        f"current version is {c.version_no}")
    vals = _validate(values, creating=False)
    if "sources" in vals:
        _check_sources_in_deal(db, decision, vals["sources"])
    if "name" in vals:
        if not vals["name"]:
            raise DealError(422, "NAME_REQUIRED", "A competitor needs a name")
        key = name_key(vals["name"])
        other = db.query(m.MarketCompetitor).filter_by(decision_id=decision.id, name_key=key).first()
        if other is not None and other.id != c.id:
            raise DealError(409, "DUPLICATE_COMPETITOR", "Another competitor has this name", vals["name"])
        c.name_key = key
    changes = {}
    for k, v in vals.items():
        old = getattr(c, k)
        if _plain(old) != _plain(v):
            changes[k] = {"from": _plain(old), "to": _plain(v)}
            setattr(c, k, v)
    _check_currency(c)
    if changes:
        c.version_no += 1
        c.updated_at = utcnow()
        record(db, decision, actor_id, "competitor_updated", f"Competitor updated: {c.name}",
               {"competitor_id": c.public_id, "changes": changes})
    return c


def set_active(db, decision: m.Decision, actor_id: Optional[int], c: m.MarketCompetitor, active: bool,
               reason: Optional[str]) -> m.MarketCompetitor:
    if not active and not (reason or "").strip():
        raise DealError(422, "REASON_REQUIRED", "Give a reason for removing the competitor")
    if c.active != active:
        c.active, c.version_no, c.updated_at = active, c.version_no + 1, utcnow()
        record(db, decision, actor_id, "competitor_restored" if active else "competitor_removed",
               f"Competitor {'restored' if active else 'removed'}: {c.name}",
               {"competitor_id": c.public_id, "reason": reason})
    return c


def import_from_diligence(db, decision: m.Decision, actor_id: Optional[int]) -> dict:
    """Competitors cited by the latest succeeded diligence run, as management claims quoting the data room.
    Existing entries are never overwritten; a matching name gains the quote as an extra source."""
    run = (db.query(m.DiligenceRun).filter_by(decision_id=decision.id, status="succeeded")
           .order_by(m.DiligenceRun.completed_at.desc().nullslast(), m.DiligenceRun.id.desc()).first())
    if run is None:
        raise DealError(409, "NO_DILIGENCE_RUN", "No completed diligence run for this deal",
                        "Run diligence over the data room first")
    created, linked, seen = [], [], set()
    for res in db.query(m.DiligenceStageResult).filter_by(run_id=run.id).order_by(m.DiligenceStageResult.seq):
        out = res.output or {}
        sources = out.get("sources") or {}
        for comp in out.get("competitors") or []:
            name = (comp.get("name") or "").strip()
            key = name_key(name)
            if not key or key in seen:
                continue
            seen.add(key)
            pos = comp.get("positioning") or {}
            quotes = []
            for ev in pos.get("evidence") or []:
                src = sources.get(str(ev.get("segment_id"))) or {}
                quotes.append({"type": "document", "segment_id": ev.get("segment_id"),
                               "document_id": src.get("document_id"), "filename": src.get("filename"),
                               "quote": (ev.get("quote") or "")[:1000]})
            existing = db.query(m.MarketCompetitor).filter_by(decision_id=decision.id, name_key=key).first()
            if existing is not None:
                new = [q for q in quotes if q not in (existing.sources or [])]
                if new:
                    existing.sources = list(existing.sources or []) + new
                    existing.version_no += 1
                    existing.updated_at = utcnow()
                    linked.append(existing.public_id)
                continue
            c = add_competitor(db, decision, actor_id, {
                "name": name[:200], "positioning": (pos.get("text") or None),
                "basis": "management_claim" if pos.get("basis") != "unavailable" else "analyst_input",
                "sources": quotes}, sources_from_run=True)
            c.diligence_ref = f"{run.public_id}:{comp.get('id')}"[:120]
            created.append(c.public_id)
    record(db, decision, actor_id, "competitors_imported", f"{len(created)} competitor(s) imported from diligence",
           {"run_id": run.public_id, "created": created, "sources_added_to": linked})
    return {"run_id": run.public_id, "created": created, "sources_added_to": linked}


def landscape(db, decision: m.Decision, include_inactive: bool = False) -> dict:
    q = db.query(m.MarketCompetitor).filter_by(decision_id=decision.id)
    if not include_inactive:
        q = q.filter_by(active=True)
    comps = q.order_by(m.MarketCompetitor.is_direct.desc(), m.MarketCompetitor.name).all()
    by_tier: dict[str, int] = {}
    by_basis: dict[str, int] = {}
    funding: dict[str, Decimal] = {}
    for c in comps:
        if c.active:
            by_tier[c.price_tier or "unknown"] = by_tier.get(c.price_tier or "unknown", 0) + 1
            by_basis[c.basis] = by_basis.get(c.basis, 0) + 1
            if c.total_funding is not None and c.currency:
                funding[c.currency] = funding.get(c.currency, Decimal(0)) + c.total_funding
    active = [c for c in comps if c.active]
    gaps = []
    if not active:
        gaps.append("No competitors recorded: the competitive landscape is unassessed")
    unsourced = [c.name for c in active if not c.sources]
    if unsourced:
        gaps.append(f"{len(unsourced)} competitor(s) have no source: {', '.join(unsourced[:5])}")
    if active and not any(c.is_direct for c in active):
        gaps.append("No direct competitor recorded")
    return {"items": [competitor_view(c) for c in comps],
            "summary": {"active": len(active), "direct": sum(1 for c in active if c.is_direct),
                        "by_price_tier": by_tier, "by_basis": by_basis,
                        "disclosed_funding_by_currency": {k: _plain(v) for k, v in funding.items()},
                        "funding_note": "sum of disclosed funding only; undisclosed rounds are not estimated"},
            "gaps": gaps}
