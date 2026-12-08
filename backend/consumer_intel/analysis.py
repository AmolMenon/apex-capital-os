"""Minimum usable consumer-intelligence analysis layer (rule-based v1).

Per collected item (deterministic, explainable, no model call):
  * sentiment: positive / negative / mixed / neutral, from cue phrases (English and
    common Hinglish) with negation handling; every cue that fired is recorded;
  * aspects: complaint / pain-point categories (taste, price, quality, delivery,
    packaging, health, service, availability);
  * signals: purchase intent, repurchase, switching or dissatisfaction (with the
    competitor named, if any), competitor comparison (and which side it favours),
    campaign / hashtag reaction;
  * products: which of the company's product terms the item mentions.

Company level: sentiment distribution and monthly trend, per-product feedback,
complaints by aspect, intent/repurchase/switching, competitor comparisons and campaign
reactions, every finding with exact supporting comments and source links, counted by
unique item AND by independent author (viral copies are linked duplicates and are not
counted twice; engagement is reach, never corroboration).

LIMITS (stated in every output): a lexicon cannot detect sarcasm or irony, misses
paraphrase, and is not calibrated; collected items are not a representative sample of
customers. Treat findings as leads for diligence, not measurements.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime
from typing import Optional

from agent_runtime.common import utcnow
from consumer_intel import evidence_quality as EQ
from consumer_intel.discovery import evidence_categories as EC
from consumer_intel.pipeline import normalize
from db.models import CIItem, CIItemAnalysis, CIReviewMeta, CITerm

ANALYZER_VERSION = "ci-rules-4"   # v2: clause-level complaint aspects; v3: evidence categories in signals;
                                  # v4: "prefer X" favours X; brand view excludes competitor-listing reviews
METHOD = ("Rule-based lexicon v2 (English + common Hinglish cue phrases, negation-aware, clause-level complaint polarity). No sarcasm or irony "
          "detection, no paraphrase understanding, not calibrated against labelled data. Collected items are not a "
          "representative sample of customers.")
MIN_SAMPLE = 30

POSITIVE = ["love", "loved", "loving", "amazing", "awesome", "great", "good", "tasty", "delicious", "yummy", "best",
            "recommend", "recommended", "worth it", "value for money", "fresh", "perfect", "excellent", "happy",
            "satisfied", "superb", "fantastic", "favourite", "favorite", "accha", "acha", "badiya", "badhiya",
            "mast", "zabardast", "kamaal", "bahut accha", "paisa vasool"]
NEGATIVE = ["bad", "worst", "terrible", "awful", "disappointed", "disappointing", "stale", "expensive", "overpriced",
            "broken", "leak", "leaks", "leaked", "leaking", "damaged", "late", "delayed", "refund", "never again", "waste", "poor",
            "horrible", "rancid", "fake", "expired", "bland", "soggy", "complaint", "scam", "bekaar", "bakwas",
            "ghatiya", "kharab", "mehenga", "mehnga", "paisa barbaad", "allergic", "rash", "sick", "regret"]
NEGATORS = {"not", "never", "no", "isn't", "wasn't", "aren't", "don't", "didn't", "doesn't", "nahi", "nahin", "mat",
            "hardly", "without"}
ASPECTS = {
    "taste": ["taste", "tastes", "flavour", "flavor", "bland", "too sweet", "too salty", "stale", "soggy", "swaad"],
    "price": ["price", "pricing", "expensive", "overpriced", "costly", "value for money", "mehenga", "mehnga",
              "cheaper", "discount"],
    "quality": ["quality", "broken", "damaged", "defect", "rancid", "expired", "fake", "insect", "fungus"],
    "delivery": ["delivery", "delivered late", "late delivery", "arrived late", "delayed", "courier", "shipping",
                 "dispatch", "never arrived", "not delivered"],
    "packaging": ["packaging", "package", "leak", "leaks", "leaked", "leaking", "seal", "carton", "box", "jar",
                  "pouch"],
    "health": ["allergic", "allergy", "rash", "sick", "side effect", "stomach", "acidity", "breakout", "itchy"],
    "service": ["customer service", "customer care", "support", "refund", "return", "no response", "helpline"],
    "availability": ["out of stock", "not available", "unavailable", "couldn't find", "could not find",
                     "sold out"],
}
INTENT = ["want to try", "wanna try", "will buy", "going to buy", "gonna buy", "where can i buy", "where to buy",
          "ordering now", "add to cart", "must try", "need to try", "lena hai", "order karna"]
REPURCHASE = ["bought again", "buying again", "reorder", "re-order", "reordered", "ordered again", "repeat order",
              "second pack", "always buy", "stocking up", "subscribed", "subscription", "dobara", "again and again",
              "my go-to", "my go to"]
SWITCH = ["switched to", "switching to", "moved to", "switched from", "never again", "stopped buying",
          "won't buy", "will not buy", "cancelled", "canceled", "going back to", "unsubscribed"]
COMPARATIVE_FOR = ["better than", "tastier than", "cheaper than", "nicer than", "fresher than", "prefer"]
COMPARATIVE_AGAINST = ["worse than", "not as good as", "costlier than", "pricier than"]


def _rx(phrase: str) -> re.Pattern:
    return re.compile(r"(?<![\w])" + re.escape(phrase) + r"(?![\w])")


_RX = {p: _rx(p) for p in set(POSITIVE + NEGATIVE + INTENT + REPURCHASE + SWITCH + COMPARATIVE_FOR
                                  + COMPARATIVE_AGAINST + [a for v in ASPECTS.values() for a in v])}


def _hits(text: str, phrases: list[str]) -> list[tuple[str, int]]:
    out = []
    for p in phrases:
        for m in _RX[p].finditer(text):
            out.append((p, m.start()))
    return out


def _negated(text: str, pos: int) -> bool:
    window = text[max(0, pos - 30):pos].split()[-3:]
    return any(w.strip(".,!?") in NEGATORS for w in window)


# Aspect words that only name a topic ("the taste", "the packaging") and are a complaint
# only in a negative clause. All other aspect words are complaints in themselves
# ("bland", "leaking", "rash", "overpriced") unless negated.
NEUTRAL_ASPECT_WORDS = {"taste", "tastes", "flavour", "flavor", "price", "pricing", "cheaper", "discount",
                        "value for money", "quality", "delivery", "courier", "shipping", "dispatch", "packaging",
                        "package", "seal", "carton", "box", "jar", "pouch", "customer service", "customer care",
                        "support", "refund", "return", "helpline"}
_CLAUSE = re.compile(r"\b(?:but|however|although|though|whereas|except|yet)\b|[.;!?]")


def _clause_polarity(c: str) -> int:
    score = 0
    for p, i in _hits(c, POSITIVE):
        score += -1 if _negated(c, i) else 1
    for p, i in _hits(c, NEGATIVE):
        score += 1 if _negated(c, i) and p != "never again" else -1
    return score


def complaint_aspects(t: str) -> list[str]:
    """Complaint categories, assessed per clause: "tastes great but the packaging leaks"
    is a packaging complaint, not a taste complaint."""
    found = set()
    for clause in (c.strip() for c in _CLAUSE.split(t)):
        if not clause:
            continue
        polarity = None
        for aspect, words in ASPECTS.items():
            for w, i in _hits(clause, words):
                if w in NEUTRAL_ASPECT_WORDS:
                    polarity = _clause_polarity(clause) if polarity is None else polarity
                    if polarity < 0:
                        found.add(aspect)
                elif not _negated(clause, i):
                    found.add(aspect)
    return sorted(found)


def analyse_text(text: str, terms: list[CITerm]) -> dict:
    t = normalize(text)
    pos = [(p, i) for p, i in _hits(t, POSITIVE) if not (p == "good" and "no good" in t)]
    neg = _hits(t, NEGATIVE)
    cues = []
    p_score = n_score = 0
    for p, i in pos:
        if _negated(t, i):
            n_score += 1
            cues.append(f"not {p}")
        else:
            p_score += 1
            cues.append(p)
    for p, i in neg:
        if _negated(t, i) and p not in ("never again",):
            p_score += 0.5           # "not bad" is weakly positive
            cues.append(f"not {p}")
        else:
            n_score += 1
            cues.append(p)
    if p_score and n_score:
        sentiment = "mixed" if abs(p_score - n_score) < 1 else ("positive" if p_score > n_score else "negative")
    elif p_score:
        sentiment = "positive"
    elif n_score:
        sentiment = "negative"
    else:
        sentiment = "neutral"
    aspects = complaint_aspects(t)
    active = [x for x in terms if x.active]
    competitors = [x.value for x in active if x.kind == "competitor" and _rx(x.normalized).search(t)]
    own = [x for x in active if x.kind in ("brand", "alias", "misspelling", "product") and _rx(x.normalized).search(t)]
    products = sorted({x.value for x in active if x.kind == "product" and _rx(x.normalized).search(t)})
    campaigns = sorted({x.value for x in active if x.kind in ("campaign", "hashtag") and _rx(x.normalized).search(t)})
    signals: dict = {}
    if _hits(t, INTENT):
        signals["purchase_intent"] = [p for p, _ in _hits(t, INTENT)]
    if _hits(t, REPURCHASE):
        signals["repurchase"] = [p for p, _ in _hits(t, REPURCHASE)]
    sw = _hits(t, SWITCH)
    if sw:
        signals["switching"] = {"cues": [p for p, _ in sw], "competitors": competitors}
    if competitors:
        fav = "unclear"
        for comp in competitors:
            ci = t.find(normalize(comp))
            for p, i in _hits(t, COMPARATIVE_FOR):
                if p == "prefer":
                    # "I prefer <X> (over <Y>)": the side named first after "prefer" is the one preferred
                    after = [(ci, "competitor")] if ci > i else []
                    after += [(j, "company") for x in own for j in [t.find(x.normalized, i)] if j > i]
                    if after:
                        fav = min(after)[1]
                    continue
                # "<own> better than <competitor>" favours the company; reversed favours the competitor
                fav = "company" if (own and i < ci) else "competitor"
            for p, i in _hits(t, COMPARATIVE_AGAINST):
                fav = "competitor" if (own and i < ci) else "company"
        if any(x in t for x in ("switched to", "switching to", "moved to", "going back to")):
            fav = "competitor"
        signals["competitor_comparison"] = {"competitors": competitors, "favours": fav}
    if campaigns:
        signals["campaign"] = campaigns
    cats = EC.categorise(text)
    if cats:
        signals["evidence_categories"] = cats
    score = round((p_score - n_score) / max(1.0, p_score + n_score), 3)
    return {"sentiment": sentiment, "score": score, "cues": cues[:20], "aspects": aspects, "signals": signals,
            "products": products}


def analyse_pending(db, company, *, limit: int = 5000, clock=utcnow) -> dict:
    """Analyse the company's pending items (the processing hand-off). Duplicate copies are
    marked skipped (their original is analysed once)."""
    terms = db.query(CITerm).filter_by(company_id=company.id).all()
    current = db.query(CIItemAnalysis.item_id).filter(CIItemAnalysis.company_id == company.id,
                                                      CIItemAnalysis.analyzer_version == ANALYZER_VERSION)
    # pending items, plus processed items not yet analysed by the current analyser version
    rows = (db.query(CIItem).filter(CIItem.company_id == company.id,
                                    (CIItem.processing_status == "pending") |
                                    ((CIItem.processing_status == "processed") & ~CIItem.id.in_(current)))
            .order_by(CIItem.id).limit(limit).all())
    done = skipped = 0
    for it in rows:
        if it.duplicate_of_id is not None:
            it.processing_status = "skipped"
            skipped += 1
            continue
        a = analyse_text(f"{it.title or ''} {it.text or ''}", terms)
        db.add(CIItemAnalysis(workspace_id=it.workspace_id, company_id=it.company_id, item_id=it.id,
                              analyzer_version=ANALYZER_VERSION, sentiment=a["sentiment"], score=a["score"],
                              cues=a["cues"], aspects=a["aspects"], signals=a["signals"], products=a["products"],
                              analyzed_at=clock()))
        it.processing_status = "processed"
        done += 1
    db.commit()
    return {"analysed": done, "skipped_duplicates": skipped, "analyzer_version": ANALYZER_VERSION}


def _example(it: CIItem, a: CIItemAnalysis) -> dict:
    return {"item_id": it.id, "platform": it.platform, "item_type": it.item_type, "url": it.url,
            "published_at": it.published_at.isoformat() + "Z" if it.published_at else None,
            "text": (it.text or it.title or "")[:600], "sentiment": a.sentiment, "source_id": it.source_id}


def _bucket():
    return {"items": 0, "authors": set(), "examples": []}


def _add(b, it, a, max_ex=3):
    b["items"] += 1
    if it.author_key:
        b["authors"].add(it.author_key)
    if len(b["examples"]) < max_ex:
        b["examples"].append(_example(it, a))


def _close(b):
    return {"items": b["items"], "independent_authors": len(b["authors"]), "examples": b["examples"]}


def insights(db, company, *, since: Optional[datetime] = None, until: Optional[datetime] = None) -> dict:
    """The company's own consumer picture. Reviews collected from a competitor's own listing (CIReviewMeta with a
    competitor) are excluded: they describe the competitor, and are reported separately as competitor reviews.
    Brand records that mention a competitor stay in (they are comparisons, counted under 'competitors')."""
    competitor_listing = db.query(CIReviewMeta.item_id).filter(CIReviewMeta.competitor.isnot(None))
    q = (db.query(CIItem, CIItemAnalysis).join(CIItemAnalysis, CIItemAnalysis.item_id == CIItem.id)
         .filter(CIItem.company_id == company.id, CIItem.duplicate_of_id.is_(None),
                 CIItemAnalysis.analyzer_version == ANALYZER_VERSION, ~CIItem.id.in_(competitor_listing)))
    if since:
        q = q.filter(CIItem.collected_at >= since)
    if until:
        q = q.filter(CIItem.collected_at < until)
    rows = q.order_by(CIItem.id).all()
    sent = Counter()
    trend: dict = defaultdict(Counter)
    authors = set()
    platforms = Counter()
    products: dict = defaultdict(lambda: {"sentiment": Counter(), "aspects": Counter(), **_bucket()})
    complaints: dict = defaultdict(_bucket)
    praise = _bucket()
    intent, repurchase, switching = _bucket(), _bucket(), _bucket()
    switch_to = Counter()
    comps: dict = defaultdict(lambda: {"favours": Counter(), **_bucket()})
    camps: dict = defaultdict(lambda: {"sentiment": Counter(), **_bucket()})
    pending = db.query(CIItem.id).filter(CIItem.company_id == company.id, CIItem.processing_status == "pending",
                                         CIItem.duplicate_of_id.is_(None), ~CIItem.id.in_(competitor_listing)).count()
    author_items = Counter(it.author_key for it, _ in rows if it.author_key)
    clusters = EQ.near_identical_clusters([(it.id, it.author_key, f"{it.title or ''} {it.text or ''}")
                                           for it, _ in rows])
    cluster_of = {i: n for n, g in enumerate(clusters) for i in g}
    evidence_rows = []
    for it, a in rows:
        cats = (a.signals or {}).get("evidence_categories") or {}
        q = EQ.item_quality(text=f"{it.title or ''} {it.text or ''}", platform=it.platform, categories=cats,
                            products=a.products or [], author_items=author_items.get(it.author_key, 0)
                            if it.author_key else 1, near_identical=it.id in cluster_of)
        evidence_rows.append({"item_id": it.id, "platform": it.platform, "author_key": it.author_key,
                              "analysis": {"aspects": a.aspects, "signals": a.signals}, "categories": cats,
                              "quality": q, "cluster": cluster_of.get(it.id), "example": _example(it, a) |
                              {"quality": q["score"]}})
    for it, a in rows:
        sent[a.sentiment] += 1
        when = it.published_at or it.collected_at
        trend[when.strftime("%Y-%m")][a.sentiment] += 1
        platforms[it.platform] += 1
        if it.author_key:
            authors.add(it.author_key)
        if a.sentiment == "positive":
            _add(praise, it, a)
        for p in a.products or []:
            products[p]["sentiment"][a.sentiment] += 1
            for asp in a.aspects or []:
                products[p]["aspects"][asp] += 1
            _add(products[p], it, a)
        if a.aspects:                       # clause-level complaints, whatever the overall tone
            for asp in a.aspects:
                _add(complaints[asp], it, a)
        elif a.sentiment in ("negative", "mixed"):
            _add(complaints["general"], it, a)
        sig = a.signals or {}
        if sig.get("purchase_intent"):
            _add(intent, it, a)
        if sig.get("repurchase"):
            _add(repurchase, it, a)
        if sig.get("switching"):
            _add(switching, it, a)
            switch_to.update(sig["switching"].get("competitors") or ["(not named)"])
        if sig.get("competitor_comparison"):
            for c in sig["competitor_comparison"]["competitors"]:
                comps[c]["favours"][sig["competitor_comparison"]["favours"]] += 1
                _add(comps[c], it, a)
        for c in sig.get("campaign") or []:
            camps[c]["sentiment"][a.sentiment] += 1
            _add(camps[c], it, a)
    n = len(rows)
    share = lambda k: round(sent[k] / n, 3) if n else None  # noqa: E731
    neg_share = share("negative")
    flags = []
    if n < MIN_SAMPLE:
        flags.append(f"insufficient_sample: {n} analysed items (< {MIN_SAMPLE}); findings are anecdotal")
    if pending:
        flags.append(f"{pending} collected items not yet analysed")
    return {
        "company": {"id": company.public_id, "name": company.name},
        "analyzer_version": ANALYZER_VERSION, "method": METHOD, "generated_at": utcnow().isoformat() + "Z",
        "sample": {"analysed_items": n, "independent_authors": len(authors), "by_platform": dict(platforms),
                   "duplicates_excluded": "duplicate copies are linked to their original and counted once"},
        "sentiment": {"counts": dict(sent), "positive_share": share("positive"), "negative_share": neg_share,
                      "net_sentiment": round((sent["positive"] - sent["negative"]) / n, 3) if n else None},
        "trend": {m: dict(c) for m, c in sorted(trend.items())},
        "products": {p: {"sentiment": dict(v["sentiment"]), "complaint_aspects": dict(v["aspects"]), **_close(v)}
                     for p, v in sorted(products.items())},
        "complaints": dict(sorted(((k, _close(v)) for k, v in complaints.items()), key=lambda kv: -kv[1]["items"])),
        "praise": _close(praise),
        "purchase_intent": _close(intent),
        "repurchase": _close(repurchase),
        "switching": {**_close(switching), "to": dict(switch_to)},
        "competitors": {c: {"favours": dict(v["favours"]), **_close(v)} for c, v in sorted(comps.items())},
        "campaigns": {c: {"sentiment": dict(v["sentiment"]), **_close(v)} for c, v in sorted(camps.items())},
        "evidence_quality": {
            "version": EQ.QUALITY_VERSION, "disclaimer": EQ.DISCLAIMER,
            "bands": dict(Counter(r["quality"]["band"] for r in evidence_rows)),
            "mean_score": round(sum(r["quality"]["score"] for r in evidence_rows) / n, 1) if n else None,
            "categories": dict(Counter(c for r in evidence_rows for c in r["categories"])),
            "method": "first-hand +30, 80+ characters +15, names a product +15, author with one item +15, "
                      "review venue +15 (other +5), near-identical wording -30; high >= 60, medium >= 35",
        },
        "near_identical": {
            "clusters": [{"item_ids": g, "size": len(g)} for g in clusters],
            "items_in_clusters": len(cluster_of),
            "independent_evidence_units": n - len(cluster_of) + len(clusters),
            "note": "near-identical wording is a pattern for review, counted once as evidence; it is not a finding "
                    "that the items are paid or fake",
        },
        "questions": EQ.answer_questions(evidence_rows, total_items=n),
        "flags": flags,
        "not_yet_built": ["model-based sentiment (sarcasm, irony, paraphrase)", "aspect extraction beyond the lexicon",
                          "calibration against human-labelled comments", "statistical significance of trends",
                          "reach-weighted views (engagement is shown as reach only)"],
    }
