"""Does a sentence state a given number?

Used to keep an analyst's correction consistent: when a statement's value is corrected, its text must not go on
stating the old value. Recognises the common ways a number is written in Indian and international investment
documents:
- plain and grouped integers (8700000, 8,700,000, 87,00,000);
- ratios written as percentages (0.42 -> 42%, 42 per cent);
- crore/lakh and million/billion multiples (300000000000 -> 30,000 crore, 300 bn).

It errs towards "not stated": text that writes the number some other way passes. That is safe, because the
check only blocks a correction whose text still states the old number.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

_SCALES = ((Decimal(10) ** 7, ("crore", "cr")), (Decimal(10) ** 5, ("lakh", "lac", "lakhs")),
           (Decimal(10) ** 9, ("billion", "bn")), (Decimal(10) ** 6, ("million", "mn", "m")))


def _plain(d: Decimal) -> str:
    return format(d.normalize(), "f")


def _western(d: Decimal) -> str:
    return f"{d:,}" if d == d.to_integral_value() else f"{d.normalize():,f}"


def _indian(d: Decimal) -> str:
    s = _plain(abs(d))
    if "." in s or len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ("-" if d < 0 else "") + ",".join(groups + [tail])


def number_forms(value) -> list[str]:
    """Regular expressions, one per way of writing `value`."""
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return []
    forms = {_plain(d), _western(d), _indian(d)}
    out = [re.escape(f) for f in forms]
    if d != 0 and abs(d) <= 1:                                   # a ratio is usually written as a percentage
        p = _plain(d * 100)
        out.append(re.escape(p) + r"\s*(?:%|per\s*cent|percent|pct)")
    if abs(d) >= 100000:
        for scale, words in _SCALES:
            q = d / scale
            if q == q.quantize(Decimal("0.01")):                 # only scale where it is written exactly
                for qs in {_plain(q), _western(q)}:
                    out.append(re.escape(qs) + r"\s*(?:" + "|".join(words) + r")\b")
    return out


def mentions(text_: str | None, value) -> bool:
    """True if the text states `value` in one of the recognised forms (not as part of a longer number)."""
    if not text_ or value is None:
        return False
    for f in number_forms(value):
        if re.search(r"(?<![\d.,])" + f + r"(?![\d]|[.,]\d)", text_, flags=re.IGNORECASE):
            return True
    return False
