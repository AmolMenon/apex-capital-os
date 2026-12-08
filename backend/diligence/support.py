"""Semantic claim-to-evidence check (M7): deterministic, rule-based, no model.

The relevance screen (`diligence/relevance.py`) asks only whether a quote shares meaning-bearing words with a claim.
This module asks whether the quote *supports* the claim, and returns one of five verdicts:

* ``supports``     - nothing below was found.
* ``qualified``    - the quote supports a weaker claim: it is forward-looking or conditional ("plans to", "expects",
                     "if") while the claim states a fact, or it covers part of a population ("some", "a pilot") while
                     the claim covers all of it. The citation is kept; the claim is flagged.
* ``misleading``   - the quote is about something else that looks the same: another subject (the category, the
                     industry average, a named competitor) or another period (FY2024 cited for FY2025). The citation
                     does not support the claim and is removed.
* ``contradicts``  - the quote says the opposite: a negation mismatch ("churn fell" / "churn did not fall"), an
                     opposite direction ("rose" / "fell", "widened" / "narrowed") or an antonym ("profit" / "loss",
                     "positive" / "negative"). The citation is removed and the contradiction recorded.
* ``unrelated``    - no shared meaning-bearing content (the relevance screen).

What it is not: an entailment model. It compares the claim with the quote clause that shares most content with it,
using word lists. It does not resolve pronouns, follow arithmetic ("doubled" vs "from 30,000 to 62,000"), or
understand sarcasm, irony or long-range negation. Every rule errs towards flagging for analyst review rather than
towards silently accepting. Scores on a labelled synthetic set are in `docs/SEMANTIC_VALIDATION.md`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

from diligence import relevance as R

VERDICTS = ("supports", "qualified", "misleading", "contradicts", "unrelated")
_RANK = {"supports": 0, "qualified": 1, "unrelated": 2, "misleading": 3, "contradicts": 4}

# ------------------------------------------------------------------ word lists
NEGATORS = {"not", "no", "never", "none", "nobody", "nothing", "neither", "nor", "without", "cannot", "lack", "lacks",
            "lacking", "absent", "fails", "failed", "unable", "nowhere"}
_NEG_PHRASES = (r"\byet to\b", r"\bno longer\b", r"\bfar from\b")
_NOT_NEGATION = (r"\bnot only\b", r"\bno\.\s", r"\bnot just\b", r"\bno doubt\b")

# opposite pairs: (positive side, negative side)
AXES: list[tuple[str, set[str], set[str]]] = [
    ("direction",
     {"rose", "rise", "rises", "rising", "risen", "increase", "increased", "increases", "increasing", "grew", "grow",
      "grows", "growing", "grown", "up", "gained", "gain", "gains", "improved", "improve", "improves",
      "improving", "expanded", "expand", "expanding", "accelerated", "accelerating", "doubled", "tripled", "climbed",
      "surged", "jumped", "strengthened", "upward"},
     {"fell", "fall", "falls", "falling", "fallen", "decrease", "decreased", "decreases", "decreasing", "declined",
      "decline", "declines", "declining", "dropped", "drop", "drops", "down", "shrank", "shrink", "shrinking",
      "shrunk", "contracted", "contracting", "worsened", "worsening", "deteriorated", "deteriorating", "slowed",
      "slowing", "decelerated", "decelerating", "halved", "plunged", "weakened", "downward"}),
    # a comparison ("lower than the deck") is not a trend ("growing 9% a year"): its own axis
    ("comparison", {"higher", "greater", "larger", "bigger"}, {"lower", "smaller", "less"}),
    ("width", {"widened", "widening", "widen", "widens"}, {"narrowed", "narrowing", "narrow", "narrows"}),
    ("result", {"profit", "profits", "profitable", "profitability", "surplus", "inflow", "inflows"},
     {"loss", "losses", "loss-making", "lossmaking", "unprofitable", "deficit", "outflow", "outflows"}),
    ("sign", {"positive"}, {"negative"}),
    ("position", {"above", "exceeds", "exceeded", "exceeding"}, {"below"}),
    ("share", {"majority"}, {"minority"}),
    ("status", {"signed", "audited", "approved", "granted", "active", "complete", "completed", "finalised",
                "finalized", "registered", "renewed"},
     {"unsigned", "unaudited", "rejected", "refused", "denied", "inactive", "pending", "incomplete", "lapsed",
      "expired", "cancelled", "terminated", "unregistered"}),
]
# axes where the opposite words are themselves the topic, so no other shared word is needed in a short claim
_TOPICAL_AXES = {"result", "status"}

HEDGES = {"expect", "expects", "expected", "expecting", "target", "targets", "targeted", "targeting", "plan", "plans",
          "planned", "planning", "aim", "aims", "aiming", "forecast", "forecasts", "forecasted", "projected",
          "projection", "projections", "projects", "will", "would", "could", "might", "intend", "intends", "intended",
          "hope", "hopes", "hoping", "if", "assuming", "assume", "assumes", "potential", "potentially", "pipeline",
          "anticipate", "anticipates", "anticipated", "budgeted", "proposed", "prospective", "aspire", "aspires",
          "goal", "ambition", "upcoming", "estimate", "estimates", "estimated"}
_HEDGE_PHRASES = (r"\bmay\b(?!\s*\d)", r"\bletter of intent\b", r"\bloi\b", r"\bin (?:talks|discussions|negotiations)\b",
                  r"\bsubject to\b", r"\bon track to\b", r"\bexpected to\b", r"\bset to\b", r"\bgoing to\b",
                  r"\bnon-binding\b", r"\bmemorandum of understanding\b", r"\bmou\b", r"\bterm sheet\b")
UNIVERSAL = {"all", "every", "always", "entire", "each", "everyone", "everybody", "universally", "whole", "100%"}
PARTIAL = {"some", "several", "few", "one", "select", "selected", "certain", "pilot", "pilots", "trial", "trials",
           "part", "partially", "partly", "majority", "most", "many", "half", "sample", "subset", "minority",
           "two", "three", "a few", "handful", "occasionally", "sometimes", "often"}
SUBJECT_SHIFT = {"market", "markets", "category", "categories", "industry", "industries", "sector", "sectors",
                 "competitor", "competitors", "competitor's", "competitors'", "rival", "rivals", "peer", "peers",
                 "average", "benchmark", "benchmarks", "incumbent", "incumbents", "leader", "leaders", "segment",
                 "nationally", "globally", "worldwide", "nationwide", "typical", "median"}
SELF = {"we", "our", "us", "ours", "company", "company's", "brand", "brand's", "business", "startup"}

_CLAUSE_SPLIT = re.compile(r"(?:[.;!?](?:\s|$))|\s\|\s|\n|,?\s+(?:but|while|whereas|although|though|however)\s+",
                           re.I)
_WORD = re.compile(r"[a-z0-9%][a-z0-9%'-]*", re.I)
_YEAR = re.compile(r"\b(?:fy|cy)\s?'?(\d{2})(?!\d)|(?<!\d)((?:19|20)\d{2})(?!\d)", re.I)
_PROPER = re.compile(r"\b[A-Z][a-z]{2,}[A-Za-z]*\b")     # a name, not an all-caps metric (CAC, AOV)
COMMON_CAPS = {"revenue", "sales", "orders", "order", "customers", "customer", "gross", "net", "margin", "margins",
               "cash", "churn", "repeat", "returns", "marketing", "total", "average", "monthly", "annual", "active",
               "the", "our", "this", "its", "their", "payback", "subscriptions", "shelf", "packaging", "retailers",
               "retailer", "products", "product", "contribution", "growth", "market", "category", "industry",
               "competitors", "typical", "sector", "we", "all", "some", "most", "every", "there", "it", "few",
               "many", "one", "each", "net", "operating", "profit", "loss", "company", "brand", "business", "team",
               "founders", "founder", "investors", "management", "price", "prices", "pricing", "costs", "cost",
               "consumers", "consumer", "users", "user", "stores", "store", "units", "volume", "share"}


@dataclass
class Assessment:
    verdict: str
    reasons: list[str] = field(default_factory=list)
    clause: str = ""

    @property
    def keeps_citation(self) -> bool:
        return self.verdict in ("supports", "qualified")


# ------------------------------------------------------------------ helpers
_COMPETITOR_REF = re.compile(r"\b(competitors?|rivals?|competing|incumbents?)\b", re.I)


def _about_competitors(clause: str, subjects: Iterable[str]) -> bool:
    """The clause speaks of competitors generically ("a competitor", "rivals") and not also of the company itself
    ("our revenue", "Brightleaf"): only then may a named competitor's figures support it."""
    low = clause.lower()
    return bool(_COMPETITOR_REF.search(clause)) and not _has(clause, SELF) and not any(s in low for s in subjects)


def _words(text: str) -> list[str]:
    return _words_n(text)


_ABBREV = re.compile(r"\b(Co|Inc|Ltd|Corp|Mr|Mrs|Ms|Dr|St|vs|approx|e\.g|i\.e|No)\.", re.I)


def clauses(text: str) -> list[str]:
    text = _ABBREV.sub(lambda m: m.group(1).replace(".", ""), text or "")    # "Brightleaf Oat Co. is" is one clause
    parts = [p.strip(" ,:-") for p in _CLAUSE_SPLIT.split(text) if p and p.strip(" ,:-")]
    return parts or [text or ""]


def _content(text: str) -> set[str]:
    return R.tokens(text)


def _axis_words() -> set[str]:
    out: set[str] = set()
    for _, p, n in AXES:
        out |= p | n
    return out


_AXIS_WORDS = _axis_words()
_AXIS_STEMS = {R._stem(w) for w in _AXIS_WORDS}


LEMMA = {"grew": "grow", "grown": "grow", "rose": "rise", "risen": "rise", "fell": "fall", "fallen": "fall",
         "shrank": "shrink", "shrunk": "shrink", "lost": "lose", "won": "win", "sold": "sell", "made": "make",
         "bought": "buy", "paid": "pay", "spent": "spend", "began": "begin", "begun": "begin", "led": "lead",
         "held": "hold", "kept": "keep", "met": "meet", "became": "become", "took": "take", "taken": "take",
         "gave": "give", "given": "give", "went": "go", "gone": "go", "saw": "see", "seen": "see", "did": "do",
         "has": "have", "had": "have", "complained": "complain", "complaints": "complain", "complaint": "complain"}
_PHRASAL = {"set", "sets", "sign", "signs", "signed", "signing", "start", "started", "scale", "scaled", "follow",
            "followed", "pick", "picked", "break", "broken", "broke", "back", "build", "built", "line", "lined", "shut",
            "close", "closed", "wind", "wound", "step", "stepped", "turn", "turned", "mark", "marked", "write",
            "written", "wrote", "cut", "pay", "paid", "top", "topped", "end", "ended", "sum", "summed", "made", "make"}
_NEG_PREFIX = ("non-", "non", "un", "in")
_SCOPE = 4          # words after a negator that it governs


def _normalise(text: str) -> str:
    t = (text or "").replace("\u2019", "'").replace("\u2018", "'")
    t = re.sub(r"\bno\.\s*(?=\w)", "number ", t, flags=re.I)
    t = re.sub(r"\bnot (only|just)\b", r"\1", t, flags=re.I)
    t = re.sub(r"\bno doubt\b", "doubtless", t, flags=re.I)
    t = re.sub(r"\b(yet to|no longer|far from)\b", "not", t, flags=re.I)
    return t


def _stem(w: str) -> str:
    return R._stem(LEMMA.get(w, w))


def _words_n(text: str) -> list[str]:
    return [w.lower().strip("'-") for w in _WORD.findall(_normalise(text))]


def _is_neg(w: str) -> bool:
    return w in NEGATORS or w.endswith("n't")


def _prefix_rest(w: str, other_words: set[str]) -> Optional[str]:
    for pre in _NEG_PREFIX:
        rest = w[len(pre):]
        if w.startswith(pre) and len(rest) >= 5 and rest in other_words:
            return rest
    return None


def _prefix_pair(a: str, b: str) -> bool:
    """Does one text use the negative-prefixed form of a word the other uses ("inactive" / "active")?"""
    wa, wb = set(_words_n(a)), set(_words_n(b))
    for x, y in ((wa, wb), (wb, wa)):
        for w in x:
            for pre in _NEG_PREFIX:
                if w.startswith(pre) and len(w) - len(pre) >= 5 and w[len(pre):] in y:
                    return True
    return False


def stems(text: str, other: str = "") -> tuple[set[str], set[str]]:
    """(content stems, stems inside the scope of a negation). A prefixed negative ("non-recurring") whose bare word
    occurs in `other` contributes the bare word's stem, negated."""
    words = _words_n(text)
    other_words = set(_words_n(other))
    content, negated = set(), set()
    scope_left = 0
    for w in words:
        if _is_neg(w):
            scope_left = _SCOPE
            continue
        rest = _prefix_rest(w, other_words)
        base = rest or w
        if len(base) >= 3 and base not in R.STOP and not base[0].isdigit():
            st = _stem(base)
            content.add(st)
            if scope_left > 0 or rest:
                negated.add(st)
        if scope_left > 0:
            scope_left -= 1
    return content, negated


def polarity(text: str, other: str = "") -> int:
    """Negations governing content the two texts share, mod 2 (0 = affirmative)."""
    c1, n1 = stems(text, other)
    c2, _ = stems(other, text) if other else (c1, set())
    return 1 if (n1 & c1 & c2) else 0


def _sides(text: str) -> dict[str, set[str]]:
    """Axis -> {'pos','neg'} found in the text, ignoring a word that is itself negated ("did not increase")
    and phrasal uses of up/down ("set up", "broken down")."""
    words = _words_n(text)
    found: dict[str, set[str]] = {}
    for i, w in enumerate(words):
        if any(_is_neg(words[j]) for j in range(max(0, i - 3), i)):
            continue
        if w in ("up", "down") and i > 0 and words[i - 1] in _PHRASAL:
            continue
        for name, p, n in AXES:
            if w in p:
                found.setdefault(name, set()).add("pos")
            elif w in n:
                found.setdefault(name, set()).add("neg")
    return found


_DEFINITE_FUTURE = {"will", "shall"}
_DEFINITE_PHRASES = (r"\bset to\b", r"\bgoing to\b")


def certainty(text: str) -> int:
    """0 = stated as fact, 1 = definite future ("will"), 2 = intended, expected or conditional."""
    words = set(_words(text))
    low = text.lower()
    if (words & (HEDGES - _DEFINITE_FUTURE)) or any(re.search(p, low) for p in _HEDGE_PHRASES
                                                     if p not in _DEFINITE_PHRASES):
        return 2
    if words & _DEFINITE_FUTURE or any(re.search(p, low) for p in _DEFINITE_PHRASES):
        return 1
    return 0


def _hedged(text: str) -> bool:
    return certainty(text) > 0


def _has(text: str, vocab: set[str]) -> bool:
    words = _words(text)
    low = " " + text.lower() + " "
    return bool(set(words) & vocab) or any(" " + v + " " in low for v in vocab if " " in v)


def _shift_terms(text: str) -> set[str]:
    # hyphenated words count by their parts too: "category-management" mentions the category, as "category manager" does
    words = _words(text)
    words += [p for w in words if "-" in w for p in w.split("-") if p]
    return {R._stem(w) for w in words if w in SUBJECT_SHIFT}


def years(text: str) -> set[int]:
    out = set()
    for short, full in _YEAR.findall(text or ""):
        out.add(2000 + int(short) if short else int(full))
    return out


def _proper(text: str) -> set[str]:
    return {w.lower() for w in _PROPER.findall(text or "")} - COMMON_CAPS - {"that", "fy"}


def best_clause(claim: str, quote: str) -> tuple[str, set[str]]:
    best, shared = "", set()
    for c in clauses(quote):
        s = (_content(claim) & _content(c)) | (stems(claim, c)[0] & stems(c, claim)[0])
        if len(s) > len(shared) or not best:
            best, shared = c, s
    return best, shared


# ------------------------------------------------------------------ the check
def assess(claim: str, quote: str, *, subjects: Iterable[str] = (), others: Iterable[str] = ()) -> Assessment:
    """Does `quote` support `claim`? `subjects`: names of the company the claim is about (optional); `others`:
    names of other entities (competitors) whose figures must not be cited for the company."""
    if not R.relevant(claim, quote) and not _prefix_pair(claim, quote):
        # opposite topical words are shared content even with no other word in common ("profitable" / "net loss")
        cs, qs = _sides(claim), _sides(quote)
        for name in (cs.keys() & qs.keys()) & _TOPICAL_AXES:
            if len(cs[name]) == 1 and len(qs[name]) == 1 and cs[name] != qs[name] and \
                    len(_content(claim) - _AXIS_STEMS) <= 1:
                return Assessment("contradicts", [f"opposite_{name}"], quote)
        return Assessment("unrelated", ["no_shared_content"])
    subjects = {s.lower() for s in subjects if s}
    others = {o.lower() for o in others if o}
    worst = Assessment("supports")
    found = []
    for cc in clauses(claim):
        ct = _content(cc)
        if not ct:
            continue
        qc, shared = best_clause(cc, quote)
        found.append((cc, _assess_clause(cc, qc, shared, ct, quote, subjects, others), shared - _AXIS_STEMS))
    # A quote about a named competitor that supports the claim's own competitor clause ("a competitor cut prices by
    # 10%") is not another entity's figure when the claim's other clauses ("customers buy on price") are compared with
    # it: those clauses rest on their own citations.
    if any(_about_competitors(cc, subjects) and a.verdict == "supports" and common for cc, a, common in found):
        found = [(cc, Assessment("supports", [], a.clause) if a.reasons == ["other_entity"] else a, common)
                 for cc, a, common in found]
    for cc, a, _common in found:
        if _RANK[a.verdict] > _RANK[worst.verdict]:
            worst = a
        elif a.verdict == worst.verdict:
            worst.reasons += [r for r in a.reasons if r not in worst.reasons]
    return worst


def _assess_clause(cc, qc, shared, ct, quote, subjects, others) -> Assessment:
    reasons: list[str] = []
    non_axis_shared = {s for s in shared if s not in _AXIS_STEMS and not s.startswith("syn:")} | \
                      {s for s in shared if s.startswith("syn:")}
    # 1. contradiction: content both texts share is negated in exactly one of them
    c_st, c_neg = stems(cc, qc)
    q_st, q_neg = stems(qc, cc)
    common = c_st & q_st
    if len(common) >= 2 and ((c_neg ^ q_neg) & common):
        return Assessment("contradicts", ["negation_mismatch"], qc)
    # 2. contradiction: opposite sides of an axis
    cs, qs = _sides(cc), _sides(qc)
    for name in cs.keys() & qs.keys():
        if len(cs[name]) == 1 and len(qs[name]) == 1 and cs[name] != qs[name]:
            short = len(ct - _AXIS_STEMS) <= 1 or len(_content(qc) - _AXIS_STEMS) <= 1   # or a field: "Status: Active"
            if non_axis_shared or (name in _TOPICAL_AXES and short):
                return Assessment("contradicts", [f"opposite_{name}"], qc)
    # 3. misleading: another subject
    q_heads = bool(_shift_terms(qc) - _shift_terms(cc))
    q_self = _has(qc, SELF) or (subjects and any(s in qc.lower() for s in subjects))
    same_name = _proper(cc) & _proper(qc)
    if q_heads and not q_self and not same_name:
        reasons.append("subject_mismatch")
    named_other = {o for o in others if o in qc.lower() and o not in cc.lower()}
    # A claim about "a competitor" or "rivals" is about the named competitor its quote reports, not another entity.
    if named_other and not (subjects and any(s in qc.lower() for s in subjects)) and \
            not _about_competitors(cc, subjects):
        reasons.append("other_entity")
    # 4. misleading: another period
    yc, yq = years(cc), years(quote)
    if yc and yq and not (yc & yq):
        reasons.append("period_mismatch")
    if reasons:
        return Assessment("misleading", reasons, qc)
    # 5. qualified: forward-looking / conditional stated as fact; part stated as whole
    if certainty(qc) > certainty(cc):
        reasons.append("forward_looking_as_fact" if certainty(cc) == 0 else "weaker_commitment")
    if _has(cc, UNIVERSAL) and _has(qc, PARTIAL) and not _has(qc, UNIVERSAL):
        reasons.append("scope_overreach")
    if reasons:
        return Assessment("qualified", reasons, qc)
    return Assessment("supports", [], qc)


def assess_many(claim: str, quotes: list[str], **kw) -> list[Assessment]:
    return [assess(claim, q, **kw) for q in quotes]


def conflicts(quotes: list[str]) -> list[tuple[int, int, str]]:
    """Pairs of cited quotes that contradict each other (index, index, reason)."""
    out = []
    for i in range(len(quotes)):
        for j in range(i + 1, len(quotes)):
            a = assess(quotes[i], quotes[j])
            if a.verdict == "contradicts":
                out.append((i, j, a.reasons[0]))
    return out


def worst(assessments: list[Assessment]) -> Optional[Assessment]:
    return max(assessments, key=lambda a: _RANK[a.verdict]) if assessments else None
