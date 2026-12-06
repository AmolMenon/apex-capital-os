"""Period labels → explicit (type, start, end) using the deal's fiscal calendar.

Types: FY, FH, FQ, FM, YTD, LTM, POINT. The fiscal year end month comes from the deal's
normalisation policy (Indian companies usually close on 31 March; it is never assumed silently:
the policy records whether the value is a placeholder or set for the deal). FY labels follow the
"year in which the fiscal year ends" convention (FY2025 / FY25 / FY 2024-25 = the year ending in
2025), which is the policy's ``fy_label_convention``.

Ambiguous labels (a bare "2025" when the year end is not December, "Q1 2025" without FY/CY,
a date that is neither a month start nor a month end in a flow table) return an issue, never a
guess.
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional

MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_name) if m})
MONTHS["sept"] = 9
_MON = r"(?P<mon>" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")"
_Y = r"(?P<y>\d{4}|\d{2})"


@dataclass(frozen=True)
class Calendar:
    fy_end_month: int = 3
    bare_year: str = "ambiguous"         # ambiguous | fiscal_end_year | calendar

    def fy_bounds(self, fy: int) -> tuple[date, date]:
        """FY<fy> ends in calendar year ``fy`` at the end of ``fy_end_month``."""
        end = _month_end(fy, self.fy_end_month)
        start_m = self.fy_end_month % 12 + 1
        start_y = fy if self.fy_end_month == 12 else fy - 1
        return date(start_y, start_m, 1), end

    def fy_of(self, d: date) -> int:
        return d.year if d.month <= self.fy_end_month else d.year + 1


@dataclass(frozen=True)
class Period:
    type: str
    start: date
    end: date
    label: str
    fiscal_year: Optional[int] = None

    @property
    def months(self) -> int:
        return (self.end.year - self.start.year) * 12 + self.end.month - self.start.month + 1

    def as_dict(self) -> dict:
        return {"type": self.type, "start": self.start.isoformat(), "end": self.end.isoformat(),
                "label": self.label, "fiscal_year": self.fiscal_year}


@dataclass
class PeriodParse:
    period: Optional[Period] = None
    issue: Optional[str] = None          # code when the label looks like a period but is not resolvable
    flags: dict = field(default_factory=dict)   # restated / audited / unaudited / provisional
    date_cell: bool = False              # header was a date value (POINT or FM depending on table)


def _month_end(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


def _year(s: str) -> int:
    y = int(s)
    return 2000 + y if len(s) == 2 else y


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, 1)


_FLAG_RX = re.compile(r"[\(\[]\s*(restated|audited|unaudited|provisional|reviewed|actuals?|estimated?|budget|"
                      r"forecast|projected)\s*[\)\]]|\b(restated|unaudited|audited|provisional)\b", re.I)
_RANGE_RX = re.compile(rf"\(\s*{_MON.replace('?P<mon>', '?P<m1>')}\s*[-–to ]+\s*"
                       rf"{_MON.replace('?P<mon>', '?P<m2>')}\s*\)", re.I)
FORWARD_LOOKING = ("budget", "forecast", "projected", "estimate", "estimated")


def _strip_flags(label: str) -> tuple[str, dict, Optional[tuple[int, int]]]:
    flags = {}
    for m in _FLAG_RX.finditer(label):
        word = (m.group(1) or m.group(2)).lower()
        flags[{"actual": "actuals"}.get(word, word)] = True
    s = _FLAG_RX.sub(" ", label)
    rng = None
    m = _RANGE_RX.search(s)
    if m:
        rng = (MONTHS[m.group("m1").lower()], MONTHS[m.group("m2").lower()])
        s = s[:m.start()] + s[m.end():]
    s = re.sub(r"[’`]", "'", s)
    return " ".join(s.replace("_", " ").split()).strip(" :.-"), flags, rng


def parse(label, cal: Calendar) -> PeriodParse:
    """Parse a header cell (text or date)."""
    if isinstance(label, datetime):
        label = label.date()
    if isinstance(label, date):
        return PeriodParse(Period("POINT", label, label, label.isoformat()), date_cell=True)
    if label is None:
        return PeriodParse()
    raw = str(label)
    s, flags, rng = _strip_flags(raw)
    res = _parse_core(s, raw.strip(), cal)
    res.flags.update(flags)
    if any(flags.get(w) for w in FORWARD_LOOKING) and res.period:
        res.issue = res.issue or "FORWARD_LOOKING_PERIOD"
    if rng and res.period and not res.issue:
        p = res.period
        start_ok = p.start.month == rng[0]
        end_ok = p.end.month == rng[1]
        if not (start_ok and end_ok):
            res.issue = "PERIOD_LABEL_MISMATCH"
            res.flags["stated_months"] = [rng[0], rng[1]]
    return res


def _parse_core(s: str, raw: str, cal: Calendar) -> PeriodParse:
    low = s.lower()
    if not low:
        return PeriodParse()
    # balance date: "As at 31 Mar 2025", "As on 31.03.2025", "31-Mar-25"
    m = re.match(rf"^(?:as\s+(?:at|on|of)\s+)?(?P<d>\d{{1,2}})(?:st|nd|rd|th)?[\s\-./]+{_MON}[\s\-./,']+{_Y}$", low)
    if m:
        return _point(int(m.group("d")), MONTHS[m.group("mon")], _year(m.group("y")), raw)
    m = re.match(r"^(?:as\s+(?:at|on|of)\s+)?(?P<d>\d{1,2})[./-](?P<m>\d{1,2})[./-](?P<y>\d{4}|\d{2})$", low)
    if m:
        return _point(int(m.group("d")), int(m.group("m")), _year(m.group("y")), raw)
    # FY: FY2025, FY25, FY 2024-25, FY24-25, 2024-25, F.Y. 2024-25
    m = re.match(r"^(?:f\.?y\.?\s*'?)(?P<a>\d{4}|\d{2})$", low)
    if m:
        return _fy(_year(m.group("a")), raw, cal)
    m = re.match(r"^(?:f\.?y\.?\s*'?)?(?P<a>\d{4}|\d{2})\s*[-–/]\s*'?(?P<b>\d{4}|\d{2})$", low)
    if m:
        a, b = _year(m.group("a")), m.group("b")
        b = int(str(a)[:2] + b) if len(b) == 2 else int(b)
        if b != a + 1:
            return PeriodParse(issue="AMBIGUOUS_PERIOD")
        if cal.fy_end_month == 12:
            return PeriodParse(issue="FY_RANGE_WITH_DECEMBER_YEAR_END")
        return _fy(b, raw, cal)
    # quarters / halves / nine-month: Q1 FY26, Q1FY2026, FY26 Q1, H1 FY26, 9M FY26, Q1 CY25
    m = re.match(r"^(?P<k>q[1-4]|h[12]|[369]m|1[12]m)\s*(?P<cy>fy|cy)?\s*'?(?P<y>\d{4}|\d{2})$", low) or \
        re.match(r"^(?P<cy>fy|cy)\s*'?(?P<y>\d{4}|\d{2})\s*(?P<k>q[1-4]|h[12]|[369]m|1[12]m)$", low)
    if m:
        return _sub_year(m.group("k"), m.group("cy"), _year(m.group("y")), raw, cal)
    # YTD / LTM to a month: "YTD Sep-25", "LTM Sep 2025", "TTM Sep'25"
    m = re.match(rf"^(?P<kind>ytd|ltm|ttm)\s*{_MON}[\s\-',]*{_Y}$", low)
    if m:
        mon, y = MONTHS[m.group("mon")], _year(m.group("y"))
        end = _month_end(y, mon)
        if m.group("kind") == "ytd":
            fy = cal.fy_of(end)
            start = cal.fy_bounds(fy)[0]
            return PeriodParse(Period("YTD", start, end, raw, fy))
        return PeriodParse(Period("LTM", _add_months(date(y, mon, 1), -11), end, raw))
    if low in ("ytd", "ltm", "ttm", "cumulative", "year to date"):
        return PeriodParse(issue="AMBIGUOUS_PERIOD")
    # months: Apr-24, Apr 2024, April'24, Sep-25, 2024-04, 04/2024
    m = re.match(rf"^{_MON}[\s\-',.]*{_Y}$", low)
    if m:
        return _month(_year(m.group("y")), MONTHS[m.group("mon")], raw, cal)
    m = re.match(r"^(?P<y>\d{4})[-/](?P<m>\d{1,2})$", low) or re.match(r"^(?P<m>\d{1,2})[-/](?P<y>\d{4})$", low)
    if m and 1 <= int(m.group("m")) <= 12:
        return _month(int(m.group("y")), int(m.group("m")), raw, cal)
    # bare year
    m = re.match(r"^(?:cy\s*)?(?P<y>(?:19|20)\d{2})$", low)
    if m:
        y = int(m.group("y"))
        if low.startswith("cy") or cal.bare_year == "calendar":
            return PeriodParse(Period("FY" if cal.fy_end_month == 12 else "CY", date(y, 1, 1), date(y, 12, 31),
                                      raw, y if cal.fy_end_month == 12 else None))
        if cal.fy_end_month == 12 or cal.bare_year == "fiscal_end_year":
            return _fy(y, raw, cal)
        return PeriodParse(issue="AMBIGUOUS_PERIOD")
    return PeriodParse()


def _point(d: int, mon: int, y: int, raw: str) -> PeriodParse:
    try:
        dt = date(y, mon, d)
    except ValueError:
        return PeriodParse(issue="INVALID_DATE")
    return PeriodParse(Period("POINT", dt, dt, raw))


def _fy(fy: int, raw: str, cal: Calendar) -> PeriodParse:
    start, end = cal.fy_bounds(fy)
    return PeriodParse(Period("FY", start, end, raw, fy))


def _month(y: int, mon: int, raw: str, cal: Calendar) -> PeriodParse:
    start = date(y, mon, 1)
    return PeriodParse(Period("FM", start, _month_end(y, mon), raw, cal.fy_of(start)))


def _sub_year(k: str, cy: Optional[str], y: int, raw: str, cal: Calendar) -> PeriodParse:
    if cy is None and cal.fy_end_month != 12:
        return PeriodParse(issue="AMBIGUOUS_PERIOD")     # "Q1 2025": fiscal or calendar quarter?
    if cy == "cy" or cal.fy_end_month == 12:
        year_start, fy = date(y, 1, 1), (y if cal.fy_end_month == 12 else None)
    else:
        year_start, fy = cal.fy_bounds(y)[0], y
    if k[0] == "q":
        n = int(k[1])
        start = _add_months(year_start, 3 * (n - 1))
        end_m = _add_months(start, 2)
        return PeriodParse(Period("FQ", start, _month_end(end_m.year, end_m.month), raw, fy))
    if k[0] == "h":
        n = int(k[1])
        start = _add_months(year_start, 6 * (n - 1))
        end_m = _add_months(start, 5)
        return PeriodParse(Period("FH", start, _month_end(end_m.year, end_m.month), raw, fy))
    months = int(k[:-1])
    end_m = _add_months(year_start, months - 1)
    return PeriodParse(Period("YTD", year_start, _month_end(end_m.year, end_m.month), raw, fy))


def looks_like_period(text) -> bool:
    """A header cell that parses to a period or fails as an ambiguous period label."""
    if isinstance(text, (date, datetime)):
        return True
    r = parse(text, Calendar())
    return r.period is not None or r.issue in ("AMBIGUOUS_PERIOD", "FY_RANGE_WITH_DECEMBER_YEAR_END")
