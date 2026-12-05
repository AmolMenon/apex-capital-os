"""Deterministic number extraction and matching (anti-fabrication gate).

Every number stated in an analysis must be traceable to a verified source quote
or to a deterministically computed metric. `numbers_in` extracts canonical
values (scale words, currency, %, thousands separators); `supported` checks a
value against an allowed set with a small relative tolerance for rounding.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

_SCALE = {"k": Decimal(1_000), "thousand": Decimal(1_000), "m": Decimal(1_000_000), "mm": Decimal(1_000_000),
          "mn": Decimal(1_000_000), "million": Decimal(1_000_000), "b": Decimal(1_000_000_000),
          "bn": Decimal(1_000_000_000), "billion": Decimal(1_000_000_000),
          # Indian and European scale words
          "lakh": Decimal(100_000), "lakhs": Decimal(100_000), "lac": Decimal(100_000), "lacs": Decimal(100_000),
          "crore": Decimal(10_000_000), "crores": Decimal(10_000_000), "cr": Decimal(10_000_000),
          "tsd": Decimal(1_000), "mio": Decimal(1_000_000), "mrd": Decimal(1_000_000_000)}
_SPACE = "[ \u00a0\u202f]"
_NUM = re.compile(
    r"(?<![\w.])(?:[$€£₹]|rs\.?|inr)?\s?("
    r"\d{1,2}(?:,\d{2})+,\d{3}"                     # Indian grouping 1,20,000 / 12,34,567
    r"|\d{1,3}(?:,\d{3})+"                            # 1,200,000
    r"|\d{1,3}(?:" + _SPACE + r"\d{3})+(?![\d.,])"   # 1 200 000 (space / no-break space)
    r"|\d{1,3}(?:\.\d{3}){2,}(?![\d])"               # 1.200.000 (dot thousands, 2+ groups)
    r"|\d+)"
    r"(\.\d+|,\d{1,2}(?=\s?(?:mio|mrd|tsd|mn|m)\b))?\s?"   # decimal point, or decimal comma before Mio/Mrd
    r"(%|percent\b|k\b|thousand\b|mm\b|mn\b|m\b|million\b|bn\b|b\b|billion\b|x\b|crores?\b|cr\b|lakhs?\b"
    r"|lacs?\b|mio\b|mrd\b|tsd\b)?", re.IGNORECASE)
_CURRENCY = re.compile(r"\s*(?:[$€£₹]|rs\b|rs\.|inr\b)", re.IGNORECASE)
TOLERANCE = Decimal("0.006")   # 0.6%: absorbs presentation rounding ("3.6M" vs 3,612,400)


def _integer_part(raw: str) -> str:
    raw = re.sub(_SPACE, "", raw).replace(",", "")
    if re.fullmatch(r"\d{1,3}(?:\.\d{3}){2,}", raw):
        raw = raw.replace(".", "")
    return raw


def _scan(text: str) -> list[tuple[Decimal, bool]]:
    """(value, bare): bare = written without currency, %, scale or multiple."""
    out = []
    for m in _NUM.finditer(text or ""):
        try:
            value = Decimal(_integer_part(m.group(1)) + (m.group(2) or "").replace(",", "."))
        except InvalidOperation:
            continue
        suffix = (m.group(3) or "").lower()
        if suffix in _SCALE:
            value *= _SCALE[suffix]
        bare = not suffix and not _CURRENCY.match(m.group(0))
        out.append((value, bare))
    return out


def numbers_in(text: str) -> list[Decimal]:
    return [v for v, _ in _scan(text)]


def is_trivial(value: Decimal, bare: bool = True) -> bool:
    """Small counts ("two founders", "3 competitors") and calendar years carry no
    factual risk on their own; a percentage, amount or multiple always needs support."""
    if bare and value == value.to_integral_value():
        if 0 <= value <= 12 or 1900 <= value <= 2100:
            return True
    return False


def variants(value: Decimal) -> set[Decimal]:
    """A fraction may be written as a percentage and vice versa."""
    return {value, value * 100, value / 100}


def matches(value: Decimal, allowed: Decimal) -> bool:
    """Magnitude match: the sign of a figure is rarely part of the written number
    ("net loss of 910,000", "-3.0% margin")."""
    value, allowed = abs(value), abs(allowed)
    if allowed == 0:
        return value == 0
    return abs(value - allowed) <= abs(allowed) * TOLERANCE


def supported(value: Decimal, allowed: set[Decimal], bare: bool = True) -> bool:
    if is_trivial(value, bare):
        return True
    return any(matches(v, a) for v in variants(value) for a in allowed)


def unsupported_numbers(text: str, allowed: set[Decimal]) -> list[str]:
    return [format(v.normalize(), "f") for v, bare in _scan(text) if not supported(v, allowed, bare)]


_NEG_TOKEN = re.compile(r"(?:-|−|\()\s?[$€£₹]?\s?\d")
_LOSS_WORDS = re.compile(r"\b(loss|losses|deficit|negative|decline|declined|decrease|burn|outflow)\b", re.I)


def _token_matches(value: Decimal, quote: str) -> list[re.Match]:
    return [m for m in _NUM.finditer(quote or "")
            if any(matches(c, value) or matches(value, c) for c in variants(_scan(m.group(0))[0][0]))]


def value_in_quote(value: float | Decimal, quote: str) -> bool:
    """The value's magnitude appears in the quote AND its sign is consistent: a
    negative figure needs a negative token ("-910,000", "(450,000)") or a loss word;
    a positive figure may not be read from a negative token."""
    v = Decimal(str(value))
    hits = _token_matches(v, quote)
    if not hits:
        return False
    negative_tokens = [m for m in hits if _NEG_TOKEN.match(quote, max(0, m.start() - 1))
                       or quote[max(0, m.start() - 1):m.start()] in ("-", "−", "(")]
    if v < 0:
        return bool(negative_tokens) or bool(_LOSS_WORDS.search(quote))
    return len(negative_tokens) < len(hits)


def percent_fraction(value: float | Decimal, quote: str) -> Decimal:
    """Fraction for a percent figure: a value written with '%' in the quote is a
    percentage (0.8 -> 0.008); otherwise values above 1 are percentages, values
    up to 1 are already fractions."""
    v = Decimal(str(value))
    for m in _token_matches(v, quote):
        if (m.group(3) or "").lower() in ("%", "percent") and matches(_scan(m.group(0))[0][0], v):
            return v / 100
    return v / 100 if abs(v) > 1 else v
