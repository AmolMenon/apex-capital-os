"""Source health, canaries and coverage reporting.

Coverage is reported in three separate stages, never merged into one "completeness":
  discovery   items a source surfaced (including duplicates and unmatched items)
  collection  items stored for the company (unique, non-duplicate; split by type)
  processing  stored items handed to and completed by downstream intelligence
plus explicit gaps: platforms Apex cannot cover, sources not subscribed, sources not
active, and per-run limitations (truncated listings, unfetched replies, quotas).
True real-world recall is NOT measured: no independent reference exists yet.
"""
from __future__ import annotations

from collections import Counter, defaultdict

from sqlalchemy import func

from agent_runtime.common import utcnow
from consumer_intel import catalog
from consumer_intel.fetcher import PolicyBlocked
from core.config import settings
from db.models import CIBatch, CIItem, CISourceHealth, CISubscription

# Canary definitions: a stable public request per source that proves the live contract
# still holds. ALL DISABLED: enabling one is part of activating that source and needs
# live collection approval. They are not run by tests or CI.
CANARIES: dict[str, dict] = {
    "hackernews_api": {"enabled": False, "request": "search_by_date?query=<approved test term>&hitsPerPage=1",
                       "expect": ["hits", "nbHits"]},
    "bluesky_public_api": {"enabled": False, "request": "app.bsky.feed.searchPosts?q=<approved test term>&limit=1",
                           "expect": ["posts"]},
    "youtube_data_api": {"enabled": False, "request": "videos?part=id&id=<company-owned video id>",
                         "expect": ["items"]},
    "reddit_data_api": {"enabled": False, "request": "r/<approved subreddit>/new?limit=1", "expect": ["data"]},
    "mastodon_api": {"enabled": False, "request": "api/v1/timelines/tag/<approved tag>?limit=1", "expect": []},
    "apple_app_store_reviews": {"enabled": False, "request": "rss/customerreviews/page=1/id=<app id>/json",
                                "expect": ["feed"]},
    "google_alerts": {"enabled": False, "request": "<operator alert feed URL>", "expect": ["feed"]},
    "talkwalker_alerts": {"enabled": False, "request": "<operator alert feed URL>", "expect": ["rss"]},
}


def record_health(db, sub: CISubscription, kind: str, status: str, detail: dict, clock=utcnow) -> CISourceHealth:
    h = CISourceHealth(workspace_id=sub.workspace_id, subscription_id=sub.id, check_kind=kind, status=status,
                       detail=detail, checked_at=clock())
    db.add(h)
    return h


def run_canary(source_id: str) -> None:
    c = CANARIES.get(source_id)
    if not c or not c["enabled"]:
        raise PolicyBlocked("canary_disabled")
    if settings.CI_LIVE_COLLECTION != "enabled" or not settings.CI_LIVE_COLLECTION_APPROVED_AT:
        raise PolicyBlocked("live_collection_disabled")
    raise PolicyBlocked("canary_not_implemented_until_activation")


def latest_health(db, sub: CISubscription):
    return (db.query(CISourceHealth).filter_by(subscription_id=sub.id)
            .order_by(CISourceHealth.checked_at.desc(), CISourceHealth.id.desc()).first())


def coverage(db, company) -> dict:
    subs = db.query(CISubscription).filter_by(company_id=company.id).all()
    by_source = {s.id: s for s in catalog.SOURCES.values()}
    sub_rows, runtime_gaps = [], Counter()
    for s in subs:
        h = latest_health(db, s)
        gaps = (h.detail or {}).get("gaps", {}) if h else {}
        runtime_gaps.update(gaps)
        src = by_source.get(s.source_id)
        sub_rows.append({"id": s.public_id, "source_id": s.source_id, "label": s.label, "mode": s.mode,
                         "status": s.status, "health": h.status if h else ("inactive" if s.status not in
                                                                         ("approved", "active") else "unknown"),
                         "last_run_at": s.last_run_at.isoformat() + "Z" if s.last_run_at else None,
                         "last_error": (h.detail or {}).get("error") if h else None, "run_gaps": gaps,
                         "capabilities": {k: vars(v) for k, v in src.capabilities.items()} if src else {},
                         "discovery_only": src.discovery_only if src else None})
    agg = db.query(func.coalesce(func.sum(CIBatch.discovered), 0), func.coalesce(func.sum(CIBatch.duplicates), 0),
                   func.coalesce(func.sum(CIBatch.unmatched), 0), func.coalesce(func.sum(CIBatch.rejected), 0),
                   func.count(CIBatch.id)).filter(CIBatch.company_id == company.id).one()
    items = (db.query(CIItem.platform, CIItem.item_type, CIItem.processing_status,
                      CIItem.duplicate_of_id.is_(None), func.count())
             .filter(CIItem.company_id == company.id)
             .group_by(CIItem.platform, CIItem.item_type, CIItem.processing_status, CIItem.duplicate_of_id.is_(None))
             .all())
    per_platform: dict = defaultdict(lambda: Counter())
    processing = Counter()
    unique = linked = 0
    for platform, itype, pstatus, is_original, n in items:
        if is_original:
            unique += n
            per_platform[platform][itype] += n
            processing[pstatus] += n
        else:
            linked += n
    collected_platforms = {s.platforms for s in [by_source[x.source_id] for x in subs if x.source_id in by_source
                                                 and x.status == "active" and not by_source[x.source_id].discovery_only]}
    collected_platforms = {p for group in collected_platforms for p in group}
    discovered_only = sorted(p for p, c in per_platform.items() if p not in collected_platforms and p != "web"
                             and set(c) <= {"alert_hit", "comment"})
    subscribed = {s.source_id for s in subs}
    return {
        "company": {"id": company.public_id, "name": company.name},
        "discovery": {"batches": int(agg[4]), "items_surfaced": int(agg[0]), "duplicates": int(agg[1]),
                      "unmatched_or_excluded": int(agg[2]), "rejected": int(agg[3])},
        "collection": {"unique_items": unique, "duplicate_copies_linked": linked,
                       "by_platform": {p: dict(c) for p, c in sorted(per_platform.items())}},
        "processing": {"pending": processing.get("pending", 0), "processed": processing.get("processed", 0),
                       "failed": processing.get("failed", 0), "skipped": processing.get("skipped", 0)},
        "subscriptions": sub_rows,
        "gaps": {
            "platforms_not_covered": [{"platform": k, "reason": v} for k, v in catalog.GAPS.items()],
            "sources_not_subscribed": sorted(set(catalog.SOURCES) - subscribed),
            "subscriptions_not_active": sorted(s.public_id for s in subs if s.status != "active"),
            "discovered_but_not_collected_platforms": discovered_only,
            "run_limitations": dict(runtime_gaps),
        },
        "completeness": {"measured": False,
                         "statement": "Counts describe what Apex discovered, collected and processed. Real-world "
                                      "coverage is not measured: there is no independent reference sample yet, "
                                      "and historical comments are not assumed to be complete."},
    }
