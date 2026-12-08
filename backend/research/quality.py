"""Deterministic source rules: provenance, quality, staleness. Pure; no database access.

Provenance decides how claims from a source are classified downstream (evidence/classify.py):
* the company's own website and catalogue are company narrative -> management claims;
* everything else collected from outside is third-party -> third-party claims.
No research source is ever a company record, so nothing collected here can become a verified company fact.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

COMPANY_SOURCES = ("company_website", "product_catalogue")

PROVENANCE = {t: ("company_narrative" if t in COMPANY_SOURCES else "third_party")
              for t in ("company_website", "product_catalogue", "customer_review", "reddit", "youtube", "social",
                        "news", "industry_report", "competitor_website", "regulatory", "founder_profile")}

BASE_QUALITY = {
    "regulatory": ("high", "official register or regulator publication"),
    "industry_report": ("medium", "third-party report; method and independence not yet reviewed"),
    "news": ("medium", "news report; usually relays company statements"),
    "founder_profile": ("low", "self-described or aggregated profile"),
    "competitor_website": ("low", "competitor's own marketing"),
    "company_website": ("low", "the company's own marketing (self-reported)"),
    "product_catalogue": ("low", "the company's own catalogue (self-reported)"),
    "customer_review": ("low", "unsampled public consumer content"),
    "reddit": ("low", "unsampled public consumer content"),
    "youtube": ("low", "unsampled public consumer content"),
    "social": ("low", "unsampled public consumer content"),
}

STALE_AFTER_DAYS = {"news": 365, "industry_report": 730, "company_website": 180, "product_catalogue": 90,
                    "competitor_website": 180, "regulatory": 1095, "founder_profile": 365, "customer_review": 365,
                    "reddit": 365, "youtube": 365, "social": 365}

_DOWN = {"high": "medium", "medium": "low", "low": "low"}


def provenance(source_type: str) -> str:
    if source_type not in PROVENANCE:
        raise ValueError(f"unknown source type: {source_type}")
    return PROVENANCE[source_type]


def quality(source_type: str, *, publisher: Optional[str], published_at: Optional[datetime],
            url: Optional[str]) -> tuple[str, str]:
    q, basis = BASE_QUALITY[source_type]
    notes = [basis]
    if not publisher:
        q = _DOWN[q]
        notes.append("publisher unknown (downgraded)")
    if published_at is None:
        q = _DOWN[q]
        notes.append("publication date unknown (downgraded)")
    if not url:
        q = _DOWN[q]
        notes.append("no URL to re-check (downgraded)")
    return q, "; ".join(notes)


def is_stale(published_at: Optional[datetime], stale_after_days: int, now: datetime) -> bool:
    """Unknown dates are treated as stale: an undated source cannot show it is current."""
    if published_at is None:
        return True
    return now - published_at > timedelta(days=stale_after_days)
