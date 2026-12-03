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
          "bn": Decimal(1_000_000_000), "billion": Decimal(1_000_000_000)}
_NUM = re.compile(
    r"(?<![\w.])[$€£₹]?\s?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s?"
    r"(%|percent\b|k\b|thousand\b|mm\b|mn\b|m\b|million\b|bn\b|b\b|billion\b|x\b)?", re.IGNORECASE)
TOLERANCE = Decimal("0.006")   # 0.6%: absorbs presentation rounding ("3.6M" vs 3,612,400)


def _scan(text: str) -> list[tuple[Decimal, bool]]:
    """(value, bare): bare = written without currency, %, scale or multiple."""
    out = []
    for m in _NUM.finditer(text or ""):
        try:
            value = Decimal(m.group(1).replace(",", "") + (m.group(2) or ""))
        except InvalidOperation:
            continue
        suffix = (m.group(3) or "").lower()
        if suffix in _SCALE:
            value *= _SCALE[suffix]
        bare = not suffix and not m.group(0).lstrip()[:1] in "$€£₹"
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


def value_in_quote(value: float | Decimal, quote: str) -> bool:
    v = Decimal(str(value))
    return any(matches(c, v) or matches(v, c) for q in numbers_in(quote) for c in variants(q))
