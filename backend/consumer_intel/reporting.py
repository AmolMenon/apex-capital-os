"""Monthly ingestion and coverage report per company.

Apex has no sentiment, conversation-intelligence or monthly-reporting system yet (they
are planned layers). This report therefore covers ingestion only and says so; it never
invents sentiment. Downstream systems consume items through the processing hand-off
(processing_status='pending')."""
from __future__ import annotations

from collections import Counter
from datetime import datetime

from sqlalchemy import func

from consumer_intel.health import coverage
from db.models import CIBatch, CIItem

DOWNSTREAM_STATUS = {
    "computed": "rule_based_v1",
    "statement": "Sentiment, complaints, intent, switching, competitor and campaign signals are computed by a "
                 "rule-based lexicon (consumer_intel/analysis.py). Model-based conversation intelligence is not "
                 "built; see 'not_yet_built' in the insights.",
}


def _insights(db, company, start, end) -> dict:
    from consumer_intel.analysis import insights

    return insights(db, company, since=start, until=end)


def month_bounds(month: str) -> tuple[datetime, datetime]:
    start = datetime.strptime(month, "%Y-%m")
    end = datetime(start.year + (start.month == 12), start.month % 12 + 1, 1)
    return start, end


def monthly_report(db, company, month: str) -> dict:
    start, end = month_bounds(month)
    rows = (db.query(CIItem).filter(CIItem.company_id == company.id, CIItem.collected_at >= start,
                                    CIItem.collected_at < end).all())
    originals = [r for r in rows if r.duplicate_of_id is None]
    by_platform = Counter(r.platform for r in originals)
    by_type = Counter(r.item_type for r in originals)
    by_source = Counter(r.source_id for r in rows)
    terms = Counter(t["kind"] + ":" + t["value"] for r in originals for t in (r.matched_terms or []))
    authors = {r.author_key for r in originals if r.author_key}
    undated = sum(1 for r in originals if r.published_at is None)
    batches = db.query(CIBatch.status, func.count()).filter(CIBatch.company_id == company.id,
                                                            CIBatch.started_at >= start,
                                                            CIBatch.started_at < end).group_by(CIBatch.status).all()
    return {
        "company": {"id": company.public_id, "name": company.name},
        "month": month,
        "ingestion": {
            "items_collected": len(rows), "unique_items": len(originals),
            "duplicate_copies_linked": len(rows) - len(originals),
            "by_platform": dict(by_platform), "by_item_type": dict(by_type), "by_source": dict(by_source),
            "distinct_pseudonymous_authors": len(authors),
            "items_without_publish_date": undated,
            "top_matched_terms": dict(terms.most_common(20)),
            "batches_by_status": {s: n for s, n in batches},
        },
        "engagement_note": "Engagement counts (likes, replies) measure reach, not corroboration; repeated or viral "
                           "copies of one post are linked as duplicates and counted once.",
        "downstream_intelligence": DOWNSTREAM_STATUS,
        "insights": _insights(db, company, start, end),
        "coverage": coverage(db, company),
    }
