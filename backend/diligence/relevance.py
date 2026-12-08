"""Citation relevance screen (deterministic, lexical). NOT an entailment check.

A verified quote supports a statement only if they share meaning-bearing content: at
least one content word (compared by stem), or a number, or a known finance
abbreviation/synonym pair. A quote with no such overlap is an irrelevant citation
(Phase 4B finding #10 / F17) and is removed from the statement; a statement left with
no support is downgraded to unverified by the validator.

What this catches: real quotes attached to unrelated claims. What it cannot catch: a
quote that shares words with a claim but does not entail it ("churn fell" cited for
"churn rose"); paraphrase with no shared vocabulary (reported as a false positive in
the evaluation scorecard). Semantic entailment needs a model and remains open.
"""
from __future__ import annotations

import re

from diligence import numbers as N

STOP = set("""a an the and or but of in on at to for from by with as is are was were be been being has have had
it its this that these those which who whom what when where why how than then there their they them we our
you your i he she his her not no yes all any each more most less least very also only just about into over under
up down out per via within without across after before during while if so such can could will would should may
might must do does did done new strong high low good well approximately around nearly roughly
company business brand brands firm management team year years month months quarter period fy""".split())
SYNONYMS = [{"revenue", "sales", "turnover", "topline", "traction", "growth"}, {"customer", "customers", "buyer", "buyers", "shopper",
            "shoppers", "consumer", "consumers", "user", "users"}, {"gm", "gross"}, {"cac", "acquisition"},
            {"aov", "basket", "order"}, {"ltv", "lifetime"}, {"churn", "attrition"}, {"repeat", "retention",
            "returning", "repurchase"}, {"burn", "cash"}, {"profit", "margin", "ebitda"}, {"loss", "losses", "deficit"}, {"store", "stores",
            "doors", "retail", "outlets"}, {"founder", "founders", "ceo", "cofounder"}]


_SUFFIXES = ("ations", "ation", "ings", "ing", "edly", "ed", "ies", "es", "s", "ly", "er", "ers")


def _stem(w: str) -> str:
    for suf in _SUFFIXES:                       # leaks/leaked/leaking -> leak
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            w = w[: -len(suf)]
            break
    return w[:5]


# multi-word paraphrases that mean the same as one synonym group (M7)
PHRASES = [(re.compile(r"\b(?:com(?:e|es|ing) back|buy(?:s|ing)? again|bought again|reorder\w*|repurchas\w*)\b"),
            "syn:repeat"),
           (re.compile(r"\b(?:los(?:e|es|ing) money|in the red|loss-making|unprofitable)\b"), "syn:loss"),
           (re.compile(r"\b(?:headcount|employees|staff|team members)\b"), "syn:headcount")]


def tokens(text: str) -> set[str]:
    low = (text or "").lower()
    words = re.findall(r"[a-z][a-z0-9'-]+", low)
    out = {tok for rx, tok in PHRASES if rx.search(low)}
    words = words + [p for w in words if "-" in w for p in w.split("-")]   # "cash-flow" also as "cash", "flow"
    for w in words:
        w = w.strip("'-")
        if len(w) < 3 or w in STOP:
            continue
        out.add(_stem(w))
        for group in SYNONYMS:
            if w in group:
                out.add("syn:" + sorted(group)[0])
    return out


def relevant(statement: str, quote: str) -> bool:
    a, b = tokens(statement), tokens(quote)
    if a & b:
        return True
    nums_q = N.numbers_in(quote)
    for v in N.numbers_in(statement):
        if not N.is_trivial(v) and any(N.matches(v, q) or N.matches(q, v) for q in nums_q):
            return True
    return not a          # a statement with no content words cannot be screened lexically
