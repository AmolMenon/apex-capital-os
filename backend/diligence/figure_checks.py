"""Structural checks that a figure's value, period and metric agree with WHERE the
value appears in its source (not only that the number appears somewhere).

* Table rows ("n: Label | v1 | v2" under a "Metric | FY2024 | FY2025" header):
  the value's column header must be the figure's period, and the row label must
  not be an alias of a different known metric.
* Narrative quotes: if the quote names fiscal periods (FY2025) or months
  (2025-12), the figure's period must be one of them.
Unknown labels and quotes without period information are accepted: these checks
only reject provable mismatches.
"""
from __future__ import annotations

import re
from typing import Optional

from diligence import numbers as N
from diligence.financials import normalize_period

_ROW = re.compile(r"^\d+: (.+)$")
_PERIOD = re.compile(r"\b(FY ?\d{4}|\d{4}-\d{2})\b")


def _cells(line: str) -> Optional[list[str]]:
    m = _ROW.match(line.strip())
    return [c.strip() for c in m.group(1).split("|")] if m else None


def _is_header(cells: list[str]) -> bool:
    return len(cells) > 1 and any(_PERIOD.fullmatch(c.replace(" ", "")) or re.fullmatch(r"FY\d{4}", c)
                                  for c in cells[1:])


def check(segment_text: str, quote: str, metric: str, period: str, value: float,
          aliases: dict[str, list[str]]) -> Optional[str]:
    """None if consistent, otherwise a rejection reason."""
    lines = (segment_text or "").split("\n")
    q = quote.strip()
    idx = next((i for i, ln in enumerate(lines) if ln.strip() == q or q in ln.strip()), None)
    cells = _cells(lines[idx]) if idx is not None else None
    if cells and len(cells) > 1:
        header = next((_cells(lines[j]) for j in range(idx - 1, -1, -1)
                       if _cells(lines[j]) and _is_header(_cells(lines[j]))), None)
        label = cells[0].lower()
        own = [a.lower() for a in aliases.get(metric, [])]
        other = [m for m, al in aliases.items() if m != metric and any(label.startswith(a.lower()) for a in al)]
        if other and not any(label.startswith(a) for a in own):
            return "figure_metric_mismatch"
        if header:
            cols = [i for i, c in enumerate(cells) if i > 0 and c and N.value_in_quote(value, c)]
            if cols:
                periods = {normalize_period(header[i]) for i in cols if i < len(header)}
                if periods and normalize_period(period) not in periods:
                    return "figure_period_mismatch"
        return None
    named = {normalize_period(p.replace(" ", "")) for p in _PERIOD.findall(q)}
    if named and re.match(r"^(FY\d{4}|\d{4}-\d{2})$", normalize_period(period)) and normalize_period(period) not in named:
        return "figure_period_mismatch"
    return None
