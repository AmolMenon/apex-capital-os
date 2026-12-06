"""Exact number parsing from spreadsheet cells and text.

A parsed number keeps what the source *stated*: the exact decimal value (before any scale),
the number of decimal places shown (its precision), how a negative was written, whether it was a
percentage, and any inline currency or scale marker ("₹42.6 Cr"). Nothing is rounded.

Spreadsheet floats: openpyxl returns numeric cells as int or float. A float is converted with
``Decimal(repr(x))`` (the shortest string that round-trips to the same binary value, which is
what the spreadsheet stores and displays at full precision) and is never used in arithmetic.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Optional

ZERO_WORDS = {"nil"}                       # a source stating "Nil" reports zero
BLANK_WORDS = {"", "n/a", "na", "n.a.", "nm", "n.m.", "not available", "--"}
DASHES = {"-", "–", "—", "−"}              # a lone dash: zero or not applicable? ambiguous, never guessed

_CCY = r"(?P<ccy>₹|rs\.?|inr|usd|us\$|\$|eur|€|gbp|£)"
_SCALE = r"(?P<scale>crores?|cr\.?|lakhs?|lacs?|lac|l|mn|million|bn|billion|k|thousands?|'000|’000)"
_NUM = r"(?P<num>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
_RX = re.compile(
    rf"^(?P<open>\()?\s*(?P<lead>[-−–])?\s*{_CCY}?\s*(?P<lead2>[-−–])?\s*{_NUM}\s*(?P<pct>%)?\s*{_SCALE}?\s*"
    rf"(?P<trail>[-−–])?\s*(?P<close>\))?$", re.I)
CURRENCY_CODES = {"₹": "INR", "rs": "INR", "rs.": "INR", "inr": "INR", "usd": "USD", "us$": "USD", "$": "USD",
                  "eur": "EUR", "€": "EUR", "gbp": "GBP", "£": "GBP"}
SCALE_FACTORS = {"crore": 10 ** 7, "crores": 10 ** 7, "cr": 10 ** 7, "cr.": 10 ** 7, "lakh": 10 ** 5,
                 "lakhs": 10 ** 5, "lac": 10 ** 5, "lacs": 10 ** 5, "l": 10 ** 5, "mn": 10 ** 6,
                 "million": 10 ** 6, "bn": 10 ** 9, "billion": 10 ** 9, "k": 10 ** 3, "thousand": 10 ** 3,
                 "thousands": 10 ** 3, "'000": 10 ** 3, "’000": 10 ** 3}


@dataclass(frozen=True)
class Parsed:
    value: Decimal                 # exact, as stated (percent already divided by 100), before scale
    places: int                    # decimal places shown in the source
    negative_style: Optional[str]  # parentheses | leading_minus | trailing_minus | None
    percent: bool
    currency: Optional[str] = None     # ISO code from an inline symbol
    inline_scale: Optional[int] = None  # factor from an inline suffix ("42.6 Cr")
    source_type: str = "text"          # text | int_cell | float_cell

    @property
    def precision(self) -> Decimal:
        return Decimal(1).scaleb(-self.places)


class NotANumber(ValueError):
    """The cell holds text that is not a number (reason in args[0])."""


def _grouping_ok(num: str) -> bool:
    if "," not in num:
        return True
    whole = num.split(".")[0]
    groups = whole.split(",")
    if len(groups[-1]) != 3:
        return False
    mids = groups[1:-1]
    # western (3,3,3) or Indian (2,2,3) grouping; mixing within one number is not accepted
    return all(len(g) == 3 for g in mids) or all(len(g) == 2 for g in mids)


def parse_text(text: str) -> Optional[Parsed]:
    """Parse a stated number. Returns None for blank / not-available markers. Raises NotANumber
    (reason ``DASH`` for a lone dash, ``TEXT`` otherwise)."""
    s = " ".join(str(text).replace(" ", " ").split())
    low = s.lower()
    if low in BLANK_WORDS:
        return None
    if low in ZERO_WORDS:
        return Parsed(Decimal(0), 0, None, False)
    if s in DASHES:
        raise NotANumber("DASH")
    m = _RX.match(s)
    if not m or not _grouping_ok(m.group("num")):
        raise NotANumber("TEXT")
    if bool(m.group("open")) != bool(m.group("close")):
        raise NotANumber("TEXT")
    signs = [k for k in ("open", "lead", "lead2", "trail") if m.group(k)]
    if len(signs) > 1:
        raise NotANumber("TEXT")      # "(-5)" or "-5-": contradictory sign notation is not interpreted
    num = m.group("num").replace(",", "")
    try:
        value = Decimal(num)
    except InvalidOperation:  # pragma: no cover - the pattern only admits decimals
        raise NotANumber("TEXT") from None
    places = len(num.split(".")[1]) if "." in num else 0
    style = {"open": "parentheses", "lead": "leading_minus", "lead2": "leading_minus",
             "trail": "trailing_minus"}.get(signs[0]) if signs else None
    if style:
        value = -value
    pct = bool(m.group("pct"))
    if pct:
        value = value / 100
        places += 2
    ccy = CURRENCY_CODES.get((m.group("ccy") or "").lower())
    scale = SCALE_FACTORS.get((m.group("scale") or "").lower())
    if pct and scale:
        raise NotANumber("TEXT")
    return Parsed(value, places, style, pct, ccy, scale)


_FMT_DECIMALS = re.compile(r"0\.(0+)")


def format_places(number_format: Optional[str]) -> Optional[int]:
    """Decimal places displayed by an Excel number format (None for General / unknown)."""
    if not number_format or number_format.lower() == "general":
        return None
    first = number_format.split(";")[0]
    m = _FMT_DECIMALS.search(first)
    return len(m.group(1)) if m else 0


def format_is_percent(number_format: Optional[str]) -> bool:
    return bool(number_format) and "%" in number_format.split(";")[0]


def format_scales_display(number_format: Optional[str]) -> bool:
    """Excel formats ending in ',' before the end (e.g. '#,##0,,') display a scaled value."""
    if not number_format:
        return False
    first = re.sub(r'"[^"]*"', "", number_format.split(";")[0])
    return re.search(r"[0#],+(?![0#,])", first) is not None


def parse_cell(value, number_format: Optional[str] = None) -> Optional[Parsed]:
    """Parse a cell value (int/float/Decimal/str/None/bool/datetime)."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise NotANumber("TEXT")
    if isinstance(value, str):
        return parse_text(value)
    if hasattr(value, "isoformat"):
        raise NotANumber("DATE")
    if isinstance(value, int):
        exact, src = Decimal(value), "int_cell"
    elif isinstance(value, Decimal):
        exact, src = value, "text"
    elif isinstance(value, float):
        exact, src = Decimal(repr(value)), "float_cell"
    else:
        raise NotANumber("TEXT")
    if not exact.is_finite():
        raise NotANumber("TEXT")
    stated = -exact.as_tuple().exponent if exact.as_tuple().exponent < 0 else 0
    shown = format_places(number_format)
    pct = format_is_percent(number_format)
    if shown is not None and pct:
        shown += 2          # 12.5% is stored as 0.125: two more places than displayed
    places = max(stated, shown) if shown is not None else stated
    return Parsed(exact, places, "leading_minus" if exact < 0 else None, pct, None, None, src)
