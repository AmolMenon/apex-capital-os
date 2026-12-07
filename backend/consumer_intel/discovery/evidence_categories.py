"""Evidence categories for consumer posts and comments.

Each item gets zero or more of:

  first_hand_experience  the writer says they used, bought or tried the product
  purchase_intent        the writer is deciding whether or what to buy, or asks for suggestions
  brand_awareness        the writer says how they came across the brand (ads, reels, influencers, word of mouth)
  criticism              the writer disputes a claim or reports a problem with the brand or product
  recommendation         the writer recommends the brand or tells someone what to get
  possible_promotion     not decided from the text alone: set when the promotional-pattern layer
                         (promo_signals) puts the item at attention "review"

Categories are rule-based and explainable: every category carries the cue phrases that matched, so a
reviewer can see why. They describe what an item says, not whether it is true, and a missing category
means no cue matched, not that the writer has no such experience.
"""
from __future__ import annotations

import re
from typing import Optional

CATEGORIES = ("first_hand_experience", "purchase_intent", "brand_awareness", "criticism", "recommendation",
              "possible_promotion")

_CUES: dict[str, list[str]] = {
    "first_hand_experience": [
        r"\bi(?:'ve| have)? (?:used|tried|bought|ordered|purchased|been using)\b",
        r"\bi use (?:it|them|their|the)\b", r"\bworked (?:well )?for me\b", r"\bin my experience\b",
        r"\bmy (?:skin|hair|order|package|parcel)\b", r"\bi (?:got|received) (?:my|the|their|it)\b",
    ],
    "purchase_intent": [
        r"\b(?:has|have) anyone (?:tried|used|bought|ordered)\b", r"\bshould i (?:buy|get|try|order)\b",
        r"\bworth (?:it|buying|the (?:price|money))\b", r"\b(?:planning|want|wanting|thinking) (?:to|of) (?:buy|order|try|get)\w*\b",
        r"\bplease suggest\b", r"\bsuggest (?:some|any|a|me)\b", r"\bwhere (?:can|do|should) i (?:buy|get|order)\b",
        r"\blooking for\b", r"\bany (?:good )?recommendations?\b",
    ],
    "brand_awareness": [
        r"\b(?:seeing|seen|saw|see) (?:\S+ ){0,4}?(?:ads?|adverts?|reels?|sponsored|promotions?|influencers?)\b",
        r"\bkeep seeing\b", r"\bheard (?:of|about)\b", r"\bcame across\b", r"\b(?:ads?|reels?) (?:for|of|from|about)\b",
    ],
    "criticism": [
        r"\bbusted\b", r"\bscam\w*\b", r"\bfake\b", r"\bfalse(?:ly)? (?:claims?|advertis\w*)\b", r"\bmisleading\b",
        r"\boverpriced\b", r"\bnot worth\b", r"\bdisappoint\w*\b", r"\bwaste of (?:money|time)\b", r"\bbroke(?: me)? out\b",
        r"\b(?:rash|irritation|allergic reaction)\b", r"\bdon't buy\b", r"\bavoid (?:it|them|this)\b", r"\bworst\b",
        r"\brip[- ]?off\b", r"\bclaims? (?:of|about|to be) .{0,60}(?:false|untrue|busted|wrong)\b",
    ],
    "recommendation": [
        r"\b(?:i'd|i would|i will|i'll) (?:go with|recommend|suggest)\b", r"\b(?:highly )?recommend(?:ed)?\b",
        r"\byou should (?:try|get|go|buy|order)\b", r"\bjust (?:get|buy|order|try)\b", r"\bgo for (?:it|them|their)\b",
        r"\bcheck out\b", r"\btry (?:them|it|their)\b", r"\b(?:has|have) (?:most|all) of (?:your|what you)\b",
    ],
}
_RX = {c: [re.compile(p, re.I) for p in ps] for c, ps in _CUES.items()}


def categorise(text: Optional[str], title: Optional[str] = None) -> dict[str, list[str]]:
    """{category: [matched cue phrases]} for the categories whose cues match title or text."""
    s = " ".join(x for x in (title, text) if x)
    out: dict[str, list[str]] = {}
    for c, rxs in _RX.items():
        hits = []
        for rx in rxs:
            hits += [m.group(0) for m in rx.finditer(s)]
        if hits:
            out[c] = sorted(set(h.lower() for h in hits))
    return out


def promotional_content(cats: dict[str, list[str]]) -> bool:
    """The item itself pushes the brand: it recommends it or reports first-hand use (input to promo_signals)."""
    return "recommendation" in cats or "first_hand_experience" in cats


def with_promotion(cats: dict[str, list[str]], attention: str) -> dict[str, list[str]]:
    out = dict(cats)
    if attention == "review":
        out["possible_promotion"] = ["promotional-pattern signals at attention 'review'"]
    return out
