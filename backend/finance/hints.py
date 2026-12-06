"""Detect stated scale, currency, tax treatment, scope, accounting basis and audit status in
table titles, sheet names, header notes and row labels.

Each detector returns every distinct value it finds (a set). The caller decides: one value is
applied and recorded with where it came from; more than one is a conflict issue; none is
"not stated" (never filled with a default unless the deal's normalisation policy says so, and then
the source is recorded as ``policy``).
"""
from __future__ import annotations

import re

# --- scale: only phrases that state a unit of presentation (not every "cr" in a word) ---------------
_SCALE_PATTERNS = [
    (10 ** 7, r"\b(?:crores?|crs?)\b"),
    (10 ** 5, r"\b(?:lakhs?|lacs?)\b"),
    (10 ** 6, r"\b(?:mn|million|mio)\b"),
    (10 ** 9, r"\b(?:bn|billion)\b"),
    (10 ** 3, r"(?:'000|’000|\b000s\b|\bin\s+thousands?\b|\(\s*thousands?\s*\)|\bthousands\b)"),
]
_SCALE_RX = [(f, re.compile(p, re.I)) for f, p in _SCALE_PATTERNS]
_UNITS_RX = re.compile(r"(?:\bin\s+(?:₹|rs\.?|inr|rupees|usd)\s*(?:\)|,|$)|\bamounts?\s+in\s+(?:₹|rs\.?|inr|rupees)"
                       r"(?:\s*\)|\s*,|\s*$|\s+(?:only|excl|incl|net|gross))|\(\s*(?:₹|rs\.?|inr|usd)\s*[,)]|"
                       r"[—–-]\s*(?:₹|inr|rs\.?)\s*$|,\s*(?:₹|inr|rs\.?)\s*[,)])", re.I)

_CCY_PATTERNS = {
    "INR": r"(₹|\brs\.?(?=\s|\d|$)|\binr\b|\brupees?\b)",
    "USD": r"(\busd\b|\bus\$|(?<![a-z])\$)",
    "EUR": r"(\beur\b|€)",
    "GBP": r"(\bgbp\b|£)",
}
_CCY_RX = {k: re.compile(v, re.I) for k, v in _CCY_PATTERNS.items()}

_TAX_INCL = re.compile(r"\b(incl(?:\.|uding|usive)?\s*(?:of\s+)?gst|gst[\s-]*inclusive|gross\s+of\s+gst|"
                       r"with\s+gst)\b", re.I)
_TAX_EXCL = re.compile(r"\b(excl(?:\.|uding|usive)?\s*(?:of\s+)?gst|gst[\s-]*exclusive|net\s+of\s+gst|"
                       r"ex[\s-]*gst|before\s+gst|without\s+gst)\b", re.I)

_SCOPE = {"standalone": re.compile(r"\bstand[\s-]*alone\b", re.I),
          "consolidated": re.compile(r"\bconsolidated\b", re.I)}

_BASIS = [
    ("ind_as", re.compile(r"\bind[\s-]*as\b", re.I)),
    ("indian_gaap", re.compile(r"\b(indian\s+gaap|i[\s-]?gaap|accounting\s+standards\s+\(as\))\b", re.I)),
    ("ifrs", re.compile(r"\bifrs\b", re.I)),
    ("us_gaap", re.compile(r"\bus[\s-]*gaap\b", re.I)),
    ("management", re.compile(r"\b(mis|management\s+(?:accounts|information|reporting|p&l))\b", re.I)),
    ("bank", re.compile(r"\bbank\s+statement\b", re.I)),
    ("tax_return", re.compile(r"\b(gstr[\s-]*\d*[a-z]?|gst\s+returns?)\b", re.I)),
    ("platform_report", re.compile(r"\b(settlement\s+report|payment\s+report|seller\s+central|"
                                   r"distributor\s+(?:secondary|stock)\s+report)\b", re.I)),
]
_AUDIT = [
    ("unaudited", re.compile(r"\bun[\s-]*audited\b", re.I)),
    ("audited", re.compile(r"(?<!un)(?<!un-)(?<!un )\baudited\b", re.I)),
    ("reviewed", re.compile(r"\blimited\s+review\b|\breviewed\b", re.I)),
    ("provisional", re.compile(r"\bprovisional\b|\bdraft\b", re.I)),
]
_RESTATED = re.compile(r"\brestated\b|\bre-stated\b", re.I)


def scales(text: str) -> set[int]:
    out = {f for f, rx in _SCALE_RX if rx.search(text or "")}
    return out


def states_units(text: str) -> bool:
    """'Amounts in ₹' / '(in INR)': explicitly stated as absolute currency units (scale 1)."""
    return bool(_UNITS_RX.search(text or ""))


def currencies(text: str) -> set[str]:
    return {k for k, rx in _CCY_RX.items() if rx.search(text or "")}


def tax(text: str) -> set[str]:
    out = set()
    if _TAX_INCL.search(text or ""):
        out.add("incl_gst")
    if _TAX_EXCL.search(text or ""):
        out.add("excl_gst")
    return out


def scope(text: str) -> set[str]:
    return {k for k, rx in _SCOPE.items() if rx.search(text or "")}


def basis(text: str) -> set[str]:
    return {k for k, rx in _BASIS if rx.search(text or "")}


def audit(text: str) -> set[str]:
    found = {k for k, rx in _AUDIT if rx.search(text or "")}
    if "unaudited" in found:
        found.discard("audited")
    return found


def restated(text: str) -> bool:
    return bool(_RESTATED.search(text or ""))
