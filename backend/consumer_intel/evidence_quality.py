"""Evidence quality for collected consumer items: near-identical clusters, a transparent per-item quality score,
and diligence questions answered with counts, sample size and source mix.

Rules only. The quality score says how informative an item is as evidence (first-hand, specific, independent,
from a review venue, not a near-copy of another item); it is not a judgement that any account is genuine, paid or
fake, and the system never classifies one as such. Questions are answered with counts and examples, never with a
conclusion the counts do not support; a sample below the minimum is labelled insufficient.
"""
from __future__ import annotations

import difflib
import re
from collections import Counter, defaultdict
from typing import Iterable, Optional

QUALITY_VERSION = "ci-evidence-quality-1"
NEAR_IDENTICAL_RATIO = 0.9
MIN_TOKENS_FOR_NEAR = 6
REVIEW_PLATFORMS = {"amazon", "flipkart", "nykaa", "myntra", "google_reviews", "google_maps", "trustpilot",
                    "mouthshut", "app_store", "play_store", "zomato", "swiggy", "purplle", "review_site"}
MIN_SAMPLE = 30
DISCLAIMER = ("Evidence quality describes how informative an item is as evidence. It is not a finding that any "
              "account is genuine, paid, fake or connected to the brand.")


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", (text or "").lower())


def near_identical_clusters(items: Iterable[tuple[int, Optional[str], str]]) -> list[list[int]]:
    """items: (item_id, author_key, text). Returns clusters (>= 2 ids) of items whose wording is near-identical
    (token sequence similarity >= 0.9). Candidates are blocked by their first three and by their last three tokens
    (a near copy almost always keeps one end) to bound the work."""
    toks = {i: _tokens(t) for i, _, t in items}
    buckets: dict[tuple, list[int]] = defaultdict(list)
    for i, t in toks.items():
        if len(t) >= MIN_TOKENS_FOR_NEAR:
            buckets[("head",) + tuple(t[:3])].append(i)
            buckets[("tail",) + tuple(t[-3:])].append(i)
    parent = {i: i for i in toks}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for ids in buckets.values():
        for a_i, a in enumerate(ids):
            for b in ids[a_i + 1:]:
                if find(a) == find(b):
                    continue
                if difflib.SequenceMatcher(None, toks[a], toks[b], autojunk=False).ratio() >= NEAR_IDENTICAL_RATIO:
                    parent[find(b)] = find(a)
    groups: dict[int, list[int]] = defaultdict(list)
    for i in toks:
        groups[find(i)].append(i)
    return sorted((sorted(g) for g in groups.values() if len(g) > 1), key=lambda g: g[0])


def item_quality(*, text: str, platform: str, categories: dict, products: list, author_items: int,
                 near_identical: bool) -> dict:
    """0-100 with the components that produced it."""
    comp = {}
    if "first_hand_experience" in (categories or {}):
        comp["first_hand"] = 30
    if len(text or "") >= 80:
        comp["specific_length"] = 15
    if products:
        comp["names_a_product"] = 15
    if author_items <= 1:
        comp["independent_author"] = 15
    comp["venue"] = 15 if (platform or "").lower() in REVIEW_PLATFORMS else 5
    if near_identical:
        comp["near_identical_wording"] = -30
    score = max(0, min(100, sum(comp.values())))
    band = "high" if score >= 60 else ("medium" if score >= 35 else "low")
    return {"score": score, "band": band, "components": comp}


QUESTIONS = [
    ("repeat_purchase", "Do customers say they buy again?",
     lambda a, c: bool((a.get("signals") or {}).get("repurchase"))),
    ("top_complaints", "What do customers complain about?",
     lambda a, c: bool(a.get("aspects"))),
    ("price_barrier", "Is price raised as a barrier?",
     lambda a, c: "price" in (a.get("aspects") or [])),
    ("safety_health", "Are there health or safety complaints?",
     lambda a, c: "health" in (a.get("aspects") or [])),
    ("switching", "Do customers say they are switching away?",
     lambda a, c: bool((a.get("signals") or {}).get("switching"))),
    ("competitor_comparison", "How do customers compare the brand with competitors?",
     lambda a, c: bool((a.get("signals") or {}).get("competitor_comparison"))),
    ("first_hand_use", "How much of the conversation is first-hand use?",
     lambda a, c: "first_hand_experience" in c),
    ("organic_awareness", "How do people say they found the brand?",
     lambda a, c: "brand_awareness" in c),
]


def answer_questions(rows: list[dict], *, total_items: int) -> list[dict]:
    """rows: [{"item_id", "platform", "author_key", "analysis": {...}, "categories": {...}, "quality": {...},
    "cluster": cluster id or None, "example": {...}}] for unique analysed items."""
    out = []
    for key, question, pred in QUESTIONS:
        hits = [r for r in rows if pred(r["analysis"], r["categories"])]
        units = {r["cluster"] if r["cluster"] is not None else f"i{r['item_id']}" for r in hits}
        authors = {r["author_key"] for r in hits if r["author_key"]}
        platforms = Counter(r["platform"] for r in hits)
        quality = Counter(r["quality"]["band"] for r in hits)
        detail = {}
        if key == "top_complaints":
            detail["by_aspect"] = dict(Counter(asp for r in hits for asp in r["analysis"].get("aspects") or [])
                                       .most_common())
        if key == "competitor_comparison":
            fav = Counter()
            for r in hits:
                cc = (r["analysis"].get("signals") or {}).get("competitor_comparison") or {}
                fav[cc.get("favours", "unclear")] += 1
            detail["favours"] = dict(fav)
        if key == "organic_awareness":
            detail["cues"] = dict(Counter(cue for r in hits for cue in r["categories"].get("brand_awareness", []))
                                  .most_common(10))
        limits = []
        if total_items < MIN_SAMPLE:
            limits.append(f"insufficient sample: {total_items} analysed items (< {MIN_SAMPLE})")
        if len(platforms) == 1 and hits:
            limits.append(f"single source: all supporting items come from {next(iter(platforms))}")
        if hits and len(authors) < max(3, len(hits) // 3):
            limits.append("few independent authors relative to supporting items")
        if total_items >= MIN_SAMPLE and len(platforms) >= 2 and len(authors) >= 10:
            support = "adequate for a lead"
        elif hits:
            support = "anecdotal"
        else:
            support = "no supporting items"
        out.append({
            "key": key, "question": question,
            "supporting_items": len(hits), "independent_evidence_units": len(units),
            "independent_authors": len(authors), "share_of_sample": round(len(hits) / total_items, 3) if total_items else None,
            "sample_size": total_items, "source_mix": dict(platforms), "quality_mix": dict(quality),
            "support": support, "limits": limits, "detail": detail,
            "examples": [r["example"] for r in sorted(hits, key=lambda r: -r["quality"]["score"])[:3]],
        })
    return out
